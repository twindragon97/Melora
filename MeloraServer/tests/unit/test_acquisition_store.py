"""H7: la cadena SQL de estados terminales no puede desincronizarse en silencio.

`acquisition/store.py::_TERMINAL_STATES_SQL` es una cadena literal, escrita a
mano y a propósito **sin derivarse** de `acquisition.models.TERMINAL_STATES`
en tiempo de ejecución -- su propio comentario explica por qué: tiene que
coincidir con el predicado del índice único parcial de la migración `0016`
(`ux_acquisition_job_active_per_variant`), y una migración ya aplicada no se
puede alterar retroactivamente si el enum cambiara. El comentario decía
"que lo note quien lo cambie", pero nada lo notaba: `AT-11`
(`test_enums_match_check_constraints.py`) compara los enums contra los
`CHECK` literales de las migraciones, no contra esta cadena de `store.py`,
así que un cambio que tocara una lista y no la otra pasaba en verde.

Esta prueba cierra ese hueco: compara directamente el conjunto de valores de
la cadena con `TERMINAL_STATES`, para que el comentario deje de ser una
promesa sin nadie detrás.
"""

from __future__ import annotations

from melora.acquisition import store
from melora.acquisition.models import TERMINAL_STATES


def _values_in_sql_literal(sql_literal: str) -> set[str]:
    """Los valores entre comillas simples de una lista SQL como
    `"'a', 'b', 'c'"`. No hace falta un parser SQL completo: `store.py` fija
    por contrato que esta cadena es siempre una lista plana de literales de
    texto separados por comas, nunca una subconsulta ni una expresión.
    """
    return {fragmento.strip().strip("'") for fragmento in sql_literal.split(",")}


def test_terminal_states_sql_coincide_con_terminal_states() -> None:
    valores_sql = _values_in_sql_literal(store._TERMINAL_STATES_SQL)
    valores_enum = {estado.value for estado in TERMINAL_STATES}

    assert valores_sql == valores_enum, (
        "`store._TERMINAL_STATES_SQL` y `models.TERMINAL_STATES` se han "
        f"desincronizado: SQL tiene {sorted(valores_sql)}, el enum tiene "
        f"{sorted(valores_enum)}. Si esto fue intencional (el enum ganó un "
        "estado terminal nuevo), hay que escribirlo también a mano en "
        "`_TERMINAL_STATES_SQL` -- y en el predicado del índice único "
        "parcial de una migración nueva, porque la de `0016` ya está "
        "aplicada y no se toca retroactivamente."
    )


def test_la_prueba_no_pasa_por_vacuidad() -> None:
    """Control: si `_TERMINAL_STATES_SQL` estuviera vacía o mal formada, la
    comparación de arriba podría pasar comparando dos conjuntos vacíos sin
    decir nada. Se afirma que ambos lados tienen contenido de verdad.
    """
    assert _values_in_sql_literal(store._TERMINAL_STATES_SQL)
    assert TERMINAL_STATES
