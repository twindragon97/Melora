"""El enum del apunte de auditoria cubre los mismos valores que el del punto de control.

Nace de una lectura del diff de P9, no de un fallo. `_record_journal_import_audit` convierte el estado del punto
de control **por valor** --`ImportedCheckpointState(result.checkpoint_state.value)`-- porque `ChangeSummary` solo
admite enums registrados en su propio `_ALLOWED_ENUMS`, asi que el de `platform.security_journal.checkpoint` no
puede viajar al apunte tal cual. La conversion es correcta hoy: los dos enums tienen los mismos tres valores.

**Por que hace falta una prueba y no basta con que coincidan.** Si alguien anade un cuarto estado al enum de la
plataforma y no al de la auditoria, la conversion lanza `ValueError` **al auditar**, y auditar ocurre DESPUES de
escribir el diario. O sea que el fallo no seria «no se pudo auditar»: seria la orden saliendo **3** --«se toco algo,
queda trabajo manual»-- en una recuperacion que en realidad habia ido bien, y el operador sin apunte de la perdida
que acaba de reconocer. El coste de separar las dos listas es asimetrico: en Python no pasa nada, y el dano aparece
en el peor momento posible del unico camino que existe para desatascar una instancia.

**Por que de arquitectura y no de unidad.** Una de unidad probaria los tres valores de hoy y seguiria verde el dia
en que alguien anada el cuarto, que es exactamente el dia que importa. Lo que no puede volver a pasar --van SEIS
veces en esta pieza-- es que **dos sitios que deciden lo mismo se separen en silencio**. Aqui se comparan los dos
conjuntos directamente, asi que anadir un miembro a uno sin tocar el otro es un fallo de esta prueba y no un fallo
en produccion el dia de una restauracion.

Se importan los dos enums en vez de leerlos con `ast` (a diferencia de AT-11, `test_enums_match_check_constraints`):
ninguno de los dos vive en una migracion, asi que importarlos no ejecuta `load_settings()`.
"""

from __future__ import annotations

from melora.audit.entry import ImportedCheckpointState
from melora.platform.security_journal.checkpoint import CheckpointState


def test_the_audit_enum_covers_every_platform_checkpoint_state() -> None:
    platform_values = {member.value for member in CheckpointState}
    audit_values = {member.value for member in ImportedCheckpointState}

    assert platform_values == audit_values, (
        "Los dos enums del estado del punto de control se han separado. `_record_journal_import_audit` convierte "
        "por valor, asi que un valor que exista solo en la plataforma hace que la auditoria lance DESPUES de "
        "escribir el diario: la orden saldria 3 en una recuperacion que fue bien, y sin apunte de la perdida. "
        f"Solo en la plataforma: {sorted(platform_values - audit_values)}. "
        f"Solo en la auditoria: {sorted(audit_values - platform_values)}."
    )


def test_every_platform_state_converts_without_raising() -> None:
    # Lo que de verdad hace la orden, ejercido sobre todos los miembros: la igualdad de conjuntos de arriba lo
    # implica, pero esta prueba falla con el MISMO error que veria el operador, que es lo que se quiere leer.
    for member in CheckpointState:
        assert ImportedCheckpointState(member.value).value == member.value
