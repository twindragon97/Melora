"""Dejar la restauracion pendiente (M25 P9, ADR-0004 §8.7): comun a reconstruir con bandera y a importar.

Ambas ordenes recrean el diario de una base que SI se restauro. Sin una senal, la compuerta abre (S1 vive en el volumen
perdido, S2 no puede disparar tras recrear el diario, S3 nace `idle`) y las sesiones y refrescos de las cuentas que la
orden resucita sobreviven. Esta marca cierra la compuerta para que el arranque de `api` reconcilie y revoque.

Un solo sitio, para que las dos ordenes no vuelvan a divergir.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.backup.restore_gate import PENDING_RECONCILIATION_STATES
from melora.platform.security_journal.reconcile import JournalReconciliationError

# Solo desde `idle`: un estado ya sin cerrar (`pending`/`running`/`failed`) cierra la compuerta por si solo y no hay que
# pisarlo (pisar un `running` rompe el reclamo de una reconciliacion viva). La migracion 0077 ya admite `pending`.
_LEAVE_RESTORE_PENDING_SQL = text(
    "UPDATE restore_reconciliation SET state = 'pending' WHERE id = 1 AND state = 'idle'"
)
_READ_RESTORE_STATE_SQL = text("SELECT state FROM restore_reconciliation WHERE id = 1")

#: Estados que ya cierran la compuerta por si solos: no hay nada que escribir y no se pisan.
#
#: **No se redefine aqui, se IMPORTA.** Estaba duplicado y habia hasta una tercera codificacion (`!= "idle"` en la
#: consola): los tres coincidian hoy, pero el dia que se anada un quinto estado al `CHECK` de la 0077 la consola
#: afirmaria en falso que la compuerta quedo cerrada mientras esta funcion lo rechazaba. Es la familia «dos sitios
#: decidiendo lo mismo», que en esta pieza va por la septima vez, y la unica cura que no depende de que alguien se
#: acuerde es que haya **un** sitio. La direccion del import (`platform` -> `backup`) ya existe en el proyecto
#: (`security_journal/export.py` importa `backup.errors`) y no crea ciclo: `restore_gate` importa `reconcile`,
#: `startup` y `writer`, y ninguno de los tres importa este modulo.
_STATES_THAT_ALREADY_CLOSE_THE_GATE = PENDING_RECONCILIATION_STATES


class RestoreStateNotLeftPending(JournalReconciliationError):
    """Tras intentarlo, el estado de restauracion no esta pendiente: la fila unica falta o sigue `idle`.

    Significa «no se ha escrito nada, es repetible»: esto corre ANTES de escribir el diario en las dos ordenes, asi que
    quien lo captura no debe tratarlo como un diario ya escrito. Sin datos de usuario."""


async def leave_restore_pending(engine: AsyncEngine) -> None:
    """Con la base declarada restaurada, deja la compuerta CERRADA para que el arranque de `api` reconcilie y revoque.

    Escribe y RELEE el estado en la misma transaccion: que el `UPDATE` no lanzara no prueba que escribiera (si la fila
    unica no esta en el volcado del operador afecta 0 filas). Si tras ello el estado es `idle` o la fila no existe,
    lanza `RestoreStateNotLeftPending`. Si ya era `pending`/`running`/`failed`, acepta sin pisarlo.

    ORDEN: va ANTES de escribir el diario, y es el CONTRARIO del apartado del punto de control (que va despues de
    validar y se revierte si el diario no se escribe). No es incoherencia, es el coste de cada exceso:
    - Un punto de control apartado de MAS niega el arranque (`TAIL_TRUNCATED`): por eso se revierte.
    - Un `pending` de MAS no quita nada: con el diario ausente el arranque ya se niega por su propia comprobacion, asi
      que no hay servicio que perder; repetir CON la bandera no lee el estado y el `UPDATE` es no-op desde `pending`; y
      si el operador acaba importando una exportacion, ese `pending` hace reconciliar y revocar, que es el lado seguro.
    - Un `pending` de MENOS es el agujero: si el diario se escribe y el `UPDATE` no llega (`JournalWrittenButNotClosed`,
      Ctrl-C tras el `fsync`, SIGKILL o corte de luz entre el `fsync` y el commit) la compuerta abre sin revocar nada, y
      repetir esta orden esta vedado porque exige el diario perdido. Escribir despues no deja cerrar esa ventana.
    No lo «arregleis» de vuelta a despues del diario. Un fallo aqui aborta ANTES de escribir nada y es repetible.
    """
    async with engine.begin() as connection:
        await connection.execute(_LEAVE_RESTORE_PENDING_SQL)
        state = (await connection.execute(_READ_RESTORE_STATE_SQL)).scalar_one_or_none()
    if state not in _STATES_THAT_ALREADY_CLOSE_THE_GATE:
        raise RestoreStateNotLeftPending(
            "No se pudo dejar la restauracion pendiente: la fila de estado de restauracion falta o sigue en reposo. "
            "No se ha escrito nada; revise la base restaurada y repita la orden."
        )


_RESTORE_GATE_TOKEN = object()


class RestoreGateClosedWitness:
    """Testigo de que `leave_restore_pending` ya dejo la compuerta de restauracion CERRADA.

    Los nucleos sincronos (`rebuild_journal_from_rows` con la declaracion, `import_journal_from_rows`) resucitan
    cuentas y escriben el diario, pero no tienen motor y no pueden cerrar la compuerta: la garantia vivia en el
    envoltorio asincrono que llama a `leave_restore_pending` antes, o sea en la funcion de FUERA y no en la que
    ESCRIBE. Un segundo llamador la habria perdido en silencio, y con ella las sesiones y refrescos de las cuentas
    resucitadas. Ahora el nucleo exige este objeto y se niega antes de escribir; `close_restore_gate` es el unico
    productor legitimo, y no se satisface con un `True`.

    Limite declarado: quien fabrique el objeto a mano (`object.__new__`, o importando el token privado) lo falsifica.
    Eso es un acto deliberado, no un olvido, y el olvido es lo que esto cubre. No hay forma de hacerlo estrictamente
    infalsificable en Python puro con un nucleo que no tiene motor.

    **El sufijo `Witness` no es ruido: evita una colision real.** `melora.backup.restore_gate.RestoreGateClosed` es
    una EXCEPCION que significa «la compuerta esta cerrada, NO arranques». Esto significa casi lo contrario: «la
    compuerta esta cerrada, ya puedes escribir». Dos clases con el mismo nombre y papeles opuestos sobre la misma
    compuerta se confunden; de ahi el nombre distinto.
    """

    __slots__ = ()

    def __init__(self, token: object) -> None:
        if token is not _RESTORE_GATE_TOKEN:
            raise TypeError("RestoreGateClosedWitness solo lo produce close_restore_gate.")

    def __init_subclass__(cls, **kwargs: object) -> None:
        raise TypeError("RestoreGateClosedWitness no se hereda: una subclase falsificaria el testigo.")


async def close_restore_gate(engine: AsyncEngine) -> RestoreGateClosedWitness:
    """Cierra la compuerta (`leave_restore_pending`, que lanza si no queda cerrada) y devuelve el testigo."""
    await leave_restore_pending(engine)
    return RestoreGateClosedWitness(_RESTORE_GATE_TOKEN)


def require_restore_gate_closed(
    restore_gate_closed: object, error_type: type[JournalReconciliationError]
) -> None:
    """Falla cerrado, ANTES de validar y de escribir, si no hay testigo de compuerta cerrada."""
    if not isinstance(restore_gate_closed, RestoreGateClosedWitness):
        raise error_type(
            "Se pidio escribir el diario de una base declarada restaurada sin haber cerrado la compuerta de "
            "restauracion; no se escribe nada."
        )
