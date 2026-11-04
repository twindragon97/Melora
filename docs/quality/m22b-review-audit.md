# M22b · Revisión y auditoría

Un apartado por diff. Cada hallazgo, cerrado o con decisión explícita (`.claude/rules/milestone-gates.md`).

## S1 · migración 0048 (`7fafa651`)

### Auditoría de seguridad: PASS (2026-11-04)

Sin hallazgos altos ni medios.

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| A1 | baja | `INSERT`/`UPDATE (artist, track, sent_at)` en `lastfm_love_sent`: una fila con nombres arbitrarios haría que un unlike posterior envíe `unlove` con esos nombres. Sin RLS, el aislamiento depende del código. Riesgo incremental casi nulo: el `api` ya escribe `lastfm_love_queue` desde 0045 | **S5**: el upsert filtra por el `user_id` del ítem, con prueba de que coincide; la sobrescritura de nombres sigue como S0-2 |
| A2 | info/baja | Leer nombres y `event_at` de `personalization_signal` amplía lo que una inyección SQL en el `api` podría leer. Hoy ningún código lo usa. Las columnas son el mínimo de §3.4 | **S3/S4**: toda lectura de `personalization_signal` y `lastfm_loved_item` con `WHERE user_id`, y prueba de aislamiento entre dos usuarios |
| A3 | baja | `UPDATE` sin columnas en `ytm_background_budget`: un `api` comprometido podría parar o inflar el cupo. El runner necesita casi todas las columnas | Aceptado. Opcional: listar columnas para que una futura no llegue sola al `api` |
| A4 | info | Desvincular, revincular a otra cuenta y la purga de instancia no borran las tablas nuevas (borrar el usuario sí, por cascada y `USER_SCOPED_TABLES`). Hoy nadie las escribe | **S8** cubre los tres caminos, no sólo desvincular |

Downgrade e interpolación sin hallazgo.

### Revisión de código: PASS (2026-11-04)

Columnas, CHECK, FK, `ON DELETE`, índices y downgrade coinciden con §3.1-3.4. Ningún CHECK impide un estado del diseño.
`track_id ON DELETE CASCADE` es el de §3.1, y `SET NULL` chocaría con el CHECK de `resolved`.

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| R1 | a corregir | §6 pide la batería de integración entera para una pieza con migración. El agente la corrió (2217 pasadas, 3 fallos: dos de permisos ya ajustados y uno de tiempos que pasa solo), pero no la repitió después de ajustarla | La batería entera se repite después de S2, con los dos diffs juntos: S2 ocupa ahora `melora_ci` y nunca van dos pytest a la vez |
| R2 | menor | `resolution_id` y `track_id` sin índice propio: borrar un `match_resolution` o una pista recorre la tabla entera | Anotado. Hoy nadie borra expedientes, y pistas sólo `demo_seed` |
| R3 | menor | Si se borra su `match_resolution`, un ítem queda en `needs_pick` con `resolution_id` nulo | **S3** trata ese caso como expediente cerrado |
| R4 | menor | Borrar la pista borra también la marca de DM-7, y el ítem puede reimportar un like que el usuario había quitado | Residuo aceptado: sólo `demo_seed` borra pistas |
| R5 | menor | No existe `test_migration_0048.py`, y 0045/0046 ahora prueban la cabeza | **I1** añade `test_migration_0048.py`: CHECK, índices y un downgrade que conserva `SELECT (user_id)` y `DELETE` |
