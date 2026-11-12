### M24c-6 · Reintento masivo de los fallidos (2026-11-12)

Especificación: `docs/specifications/m24c-downloads.md` §6 (§6.3.1 y casos límite, `adf7cffc`, `26c79451`). ADR-0005
«Precisión 2026-11-11 (M24c-6)». Ningún camino reencola un job `failed`: por cada F reintentable, sus solicitantes
pasan a un job nuevo o al vivo de la misma variante, igual que «Try again» de M24c-5. Sin migración: `melora` sigue
en `0067_queue_admin_writes`.

**Servidor:**

| Pieza | Commit | Qué es |
|---|---|---|
| S7a | `77a6d9c8` | `failed_predicate.py`: un único predicado de fallido; no cuenta pistas ya disponibles |
| S7b | `393a3ccd` | `store.move_requesters_to_job`: copia estado, origen y fechas; cierra las filas de F |
| S7c | `ee640581` | auditoría `downloads.failed_jobs.retried`, solo `{jobs, requesters}` |
| S7d | `648e1489` | selección bloqueada: tope 1000 (422), `expected` (409), claves 5 ordenadas, `FOR UPDATE`, relectura |
| S7e | `7e8f2c2b` | servicio en una transacción: crear o converger, mover, reapuntar lotes, rango, auditar |
| S7f | `743383f9` | `POST /api/v1/admin/downloads/failed-jobs/retry` |
| R13 | `04d60a88` | 503 (no 500) si el job vivo termina en plena carrera; 409 antes de tomar ningún lock |
| fixture | `522070d4` | la fixture `client` cierra los hubs de tiempo real (deadlock de §48m.6) |

**Integración:**
- I8a `d2c5f9bc`: 8 pruebas (clases, cancelados, 409 sin cambios, convergencia, pausa propia, lotes, auditoría).
- I8b `ac5f453f`: carrera con el «Try again» de un solicitante (I6 de §6.6), en los dos órdenes y sin puertas.
- I8c `17b51817`: carrera con la admisión de un tercero que crea el job vivo.

**Cliente:**

| Pieza | Commit | Qué es |
|---|---|---|
| C6a | `6a73f483` | repositorio: resultado sellado (aplicado, 409 con número, 422, 403, 503, fallo) |
| C6b | `cfb2e2a9` | fila con sus tres textos: «N can be retried», «Nothing to retry», «No failed downloads» |
| C6c | `dd966861` | confirmación 07 / D07, título en singular con 1 (decisión del owner) |
| C6d | `1692ce51` | controlador y cableado: reintenta, reabre con el número nuevo y avisa |
| R14a | `4b91aefa` | comprobación de sesión antes del POST y de reabrir; `enableDrag: false` |
| R14b | `bdd30da0` | el 409 nunca pasa en silencio: línea «The number of failed downloads changed.» y aviso |
| R14c | `5b7839ba` | rueda quieta con movimiento reducido; espaciado del HTML |
| R15 | `75d0de0e` | el aviso «nothing left» se va cuando vuelve a haber reintentables |

**Mutaciones vistas en rojo y revertidas** (una por pieza, dichas en cada commit). Las obligatorias de §6.6:
- quitar el filtro de clase y quitar `expected` (S7d);
- copiar siempre `active` (S7b, I8a);
- no converger (I8a, I8c: 503 en vez de 200);
- registrar una clave de más en la auditoría (S7c);
- sin la clave 5 en la carrera: solicitante perdido y `40P01` (I8b).

**Revisión y auditoría:**
- Servidor: revisión PASS con hallazgos, arreglados en R13; auditoría PASS. Re-revisión y re-auditoría de R13: PASS.
- Cliente: revisión **FAIL** (sesión cruzada al reabrir, 409 silencioso, movimiento reducido), arreglada en
  R14a-c. Re-revisión de R14: PASS con observaciones, que dieron R15. Re-auditoría de R14: PASS.
- Re-revisión y re-auditoría de R15: PASS.
- No bloqueantes en `docs/improvements.md` §48n.1-12.

**Baterías:**
- Cliente: 4600 verdes.
- Servidor, unitarias + arquitectura: 7526 verdes.
- Integración completa sobre el árbol final: **2718 verdes, 1 omitida**, sin errores (2 h 05 min). El deadlock de
  §48m.6 ya no aparece.

**Rebuild:** imágenes previas como `melora-api:pre-m24c6` y `melora-worker:pre-m24c6`; `api` sana, `/healthz` 200,
worker con 4 slots; la ruta nueva responde 401 sin sesión.

**Recorrido §6.5 en el banco** (`melora_ci`, puerto 8001; emulador como scratch-admin, APK recompilado sobre
`75d0de0e`). Cola en pausa global para que nada arranque.

| Criterio | Visto en pantalla | Medido en base / API |
|---|---|---|
| 1 | FAILED 5 · «3 can be retried» | 3 `transient`/`rate_limited` + 2 `not_found`; `retryable_failed` 3 |
| 2 | Hoja «Retry 3 failed downloads?» con «2 more failed for good…»; al confirmar, QUEUED 3 / FAILED 2 | 3 jobs nuevos `queued`, F `failed` con filas `cancelled`; auditoría `{jobs: 3, requesters: 4}` |
| 3 | En Downloads de scratch-admin, Rime pasa de FAILED a QUEUED #3 sin tocar la pantalla (reintento por API) | El oyente recibe `downloads.changed` con sus filas `queued` 124 ms después del toque |
| 4 | Solo permanentes: fila apagada «Nothing to retry»; al tocarla no se abre nada | `retryable_failed` 0 |
| 5 | Hoja abierta con «Retry 2»; falla un tercero; al confirmar se reabre con «The number of failed downloads changed.» y «Retry 3» | El 409 no mueve nada: los 3 siguen `failed`/`active` y no hay segunda auditoría |

Notas del recorrido:
- El criterio 3 se vio con la cuenta admin, que también es solicitante; para el Listener se midió el evento en
  vivo, no se vio en pantalla.
- No se reanudó la cola: los jobs reintentados son jobs normales en cola, cuyo camino de descarga no cambia.
- Un toque mío cayó en «Maximum parallel jobs» porque la lista se había desplazado; se canceló sin guardar.

**Al terminar:**
- El emulador vuelve a 8000 como joel.
- El banco queda desmontado (contenedores, volúmenes, `bench_off`) y las claves borradas.
- La instancia del owner sigue sana (`/healthz` 200). En ella no se forzó nada ni se crearon cuentas.
