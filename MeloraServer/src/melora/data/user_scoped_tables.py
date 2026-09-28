"""Registro único de tablas por usuario (ADR-0004 §7, D-86).

Toda tabla de datos por usuario lleva `user_id` (directo o por cadena de
propiedad) y se declara aquí. Tres consumidores lo usan: la prueba de
aislamiento de D-03, la prueba de borrado de D-24 y el paso de verificación
de la reconciliación de restauración (M25). Una tabla con una columna
`user_id` que no esté en este registro debe hacer fallar la build: es
exactamente lo que comprueba
`tests/integration/test_user_scoped_tables_registry.py` contra un esquema
real.

`app_user` **no** entra: es la tabla de identidad, no una tabla *de* un
usuario (igual que `user_tombstone`, que tampoco tiene `user_id`, ADR-0004
§7).

`refresh_token` (M4 §2.2) **tampoco** entra, y no es un olvido: su criterio
de pertenencia es `session_id`, no `user_id` -- no tiene columna `user_id`
en absoluto, ni siquiera indirecta, porque el borrado de un usuario ya le
llega por la cascada `app_user -> session -> refresh_token`
(`ON DELETE CASCADE` en las dos relaciones). El registro de este módulo
declara columnas `user_id` (directas o por cadena de propiedad); una tabla
sin ninguna no tiene nada que declarar aquí.
"""

from __future__ import annotations

# Tabla -> columna que referencia al usuario propietario. M3 solo tiene
# referencia directa; una tabla que solo llegue a `user_id` por cadena de
# propiedad (join a través de otra tabla) documentaría aquí esa cadena el
# día que exista, en vez de una columna.
USER_SCOPED_TABLES: dict[str, str] = {
    "session": "user_id",
    # M5 §2.2: las excepciones de permisos de un usuario son datos **suyos**.
    # Sí entran aquí, a diferencia de `refresh_token`: tienen columna
    # `user_id` directa, y al borrar un usuario deben irse con él -- una
    # concesión huérfana sería un privilegio sin dueño.
    "user_permission_grant": "user_id",
}
