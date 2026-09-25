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
"""

from __future__ import annotations

# Tabla -> columna que referencia al usuario propietario. M3 solo tiene
# referencia directa; una tabla que solo llegue a `user_id` por cadena de
# propiedad (join a través de otra tabla) documentaría aquí esa cadena el
# día que exista, en vez de una columna.
USER_SCOPED_TABLES: dict[str, str] = {
    "session": "user_id",
}
