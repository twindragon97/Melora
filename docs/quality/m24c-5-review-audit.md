### M24c-5 · «Try again» que no toca a los demás (2026-11-11)

Especificación: `docs/specifications/m24c-downloads.md` §5.2.1, con las precisiones del 2026-11-11. ADR-0005
«Enmienda 2026-11-11» (`86d0c75a`). Decisión de producto: **D-345 Q0, opción B**. «Try again» ya no reencola un
job `failed` compartido. Cierra las solicitudes propias sobre él y crea un job nuevo, o converge con el vivo.
Sin migración: `melora` sigue en `0067_queue_admin_writes`. Sin cambios en el cliente.

**Servidor:**

| Pieza | Commit | Qué es |
|---|---|---|
| S6a | `4678f6e8` | `close_own_failed_requests` + job nuevo o convergencia; se retira `retry_failed_job` |
| S6b | `dfe621ec` | `repoint_active_items_from_failed_jobs`: los ítems de lote activos del propio usuario pasan al job destino |
| R11 | `a49d040a` | dos `failed` propios se cierran a la vez; la cuota exige `429 too_many_active_requests` exacto |
| R12 | `a2201e85` | las pruebas unitarias fijan el orden: cierre, creación, reapuntado, adjuntar |

**Integración:**
- I5a `117148b8`: el reintento adaptado al job nuevo.
- I5b `3130b495`: 8 pruebas de aislamiento. No se tocan las filas, la versión ni la cuota de otra cuenta.
- I5c `8d88fc08`: la carrera de dos reintentos y el reapuntado de lotes.
- `8d702db9`: dos pruebas antiguas (`test_m15_fixes`, `test_own_pause`) que la batería completa encontró afirmando
  el reencolado viejo. Ahora afirman la semántica nueva.

**Mutaciones vistas en rojo y revertidas:**
- I5a: reutilizar el `job_id` viejo.
- I5b: el cierre reescrito para reencolar, que da `assert 2 == 1`.
- I5c: quitar el filtro `item.state`.
- `8d702db9`: quitar la llamada al cierre, que pone las dos pruebas en rojo.

**Revisión y auditoría.** Hubo una ronda de cada una, y después re-revisión y re-auditoría de R11 y R12. Todas acaban
en **PASS**. Los hallazgos no bloqueantes están en `docs/improvements.md` §48m:
1. Crece el histórico de `failed`.
2. La convergencia delata la petición ajena (ya pasaba antes).
3. La carrera con el reintento de admin de M24c-6.
4. Un caso límite del atajo idempotente.
5. Dos aserciones de aislamiento que faltan.

La re-revisión de `8d702db9` también da **PASS**, con dos detalles menores en `test_m15_fixes.py` que no se
corrigen:
- no afirma que el job viejo siga `failed` (lo cubre `test_own_pause`);
- el nombre de la prueba aún dice «reactivando».

**Baterías:**
- Unitarias + arquitectura: 7502 verdes y 3 omitidas.
- Integración completa:
  - Primera ejecución: 2695 verdes, 1 omitida, las 2 pruebas antiguas de arriba y 1 error de preparación.
  - Las 2 pruebas antiguas, adaptadas: 22 verdes en sus dos ficheros.
  - El error es un deadlock intermitente en la fixture de `test_admin_queue_account.py`, de M24c-4 (§48m.6). Ese
    fichero salió verde en una repetición aislada.

**Rebuild:**
- Las imágenes previas quedan como `melora-api:pre-m24c5` y `melora-worker:pre-m24c5`.
- `api` y `worker` reconstruidos y sanos, con alembic en `0067`.
- Planificador en 2 | 0.5 | 20000; worker con 4 slots.

**Recorrido §5.6 en el banco** (`melora_ci`, puerto 8001, emulador como B = oyente, A = admin2 por API):

| Paso | Visto en pantalla (B) | Medido en base |
|---|---|---|
| Cola en pausa; A y B piden la misma pista; fallo forzado | Fear of the Dark en FAILED con «Try again» | job `cb7e9ef0` `failed`, A y B `active`; versión 2 / 2 |
| A pulsa «Try again» (API) | B sigue en FAILED, sin cambios | A `cancelled` sobre `cb7e9ef0` y `active` sobre el nuevo `5296a942` (`queued`); B intacto; versión A 3, **B 2** |
| B pulsa «Try again» (emulador) | QUEUED · «Downloads are paused by the administrator» · #1 | B `cancelled` sobre `cb7e9ef0` y `active` sobre `5296a942`; **un solo job vivo**; versión B 3 |
| Se reanuda la cola | «Nothing downloading» | `5296a942` `available`, con A y B |

**Al terminar:**
- El emulador vuelve a 8000 como joel.
- El banco queda desmontado (contenedores, volúmenes, `bench_off`) y las claves borradas.
- La instancia del owner sigue sana (`/healthz` 200).

**Incidencia del recorrido:** un toque fuera del campo de contraseña escribió la clave de la cuenta del banco en el
campo de usuario, y salió en la lectura de pantalla. La cuenta solo existía en `melora_ci`, en localhost, y se borró
con el banco.
