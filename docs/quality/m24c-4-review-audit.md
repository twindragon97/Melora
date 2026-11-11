### M24c-4 · Ficha de una cuenta en la cola de descargas (2026-11-11)

Especificación: `docs/specifications/m24c-downloads.md` §4, con las precisiones del 2026-11-11 (`c137286f`).
Decisión de producto: **D-351** (X para cerrar el panel D05 y ajustes de la cola bajo la tabla mientras está abierto).
Sin migración: `melora` sigue en `0067_queue_admin_writes`.

**Servidor:**

| Pieza | Commit | Qué es |
|---|---|---|
| S5a | `232d82d6` | `GET /api/v1/admin/downloads/queue/accounts/{user_id}`. Mismos predicados que la lista de la cola; `state` del job, nunca de la fila; artista principal |
| S5b | `8b3b7da1` | `AdminAccountInterest`: anotación de interés por una cuenta con `?register`, aparte de la de la cola |
| S5c | `9bf9982c` | evento `admin.downloads_account.changed`, con lectura agrupada por cuenta y carátula sin firmar |
| S5d | `43162934` | `admin.download.progress` solo a quien mira una cuenta con ese job descargando |
| R9a | `043d711f` | el olvido de la anotación es condicionado y cubre todo camino que no da 200 |
| R9b | `0532f9be` | la primera foto del hub no es más vieja que el `GET` |
| R9c | `6c913e1f` | olvido por testigo y primera foto por generación |

**Cliente:**

| Pieza | Commit | Qué es |
|---|---|---|
| C5a | `239b95ea` | datos y estado de la ficha |
| C5b | `0ded240c` | pantalla móvil 05 |
| C5c | `4a9a58c0` | panel de escritorio D05 |
| C5d | `cb5bfc07` | tiempo real en la ficha |
| D-351 | `ff0f7306` | X y ajustes bajo la tabla en D05 |
| R10a | `0e53ef48` | un anuncio por cambio, no por tic de progreso; la barra no retrocede |
| R10b | `2619a099` | la ficha y el panel siguen a la sesión; cursor de mano en fila y X |
| R10c | `8bcfecfc` | prueba de que vaciar la ficha no anuncia otra vez (vista en rojo con mutación y revertida) |

**Integración:** I7a `b643de69` (10 pruebas del `GET`) e I7b `8f4b21fd` (3 del tiempo real).

**Revisión y auditoría.** Una ronda de cada para el servidor y otra para el cliente, y re-revisión y re-auditoría de
los arreglos. Todas acaban en **PASS**. Lo que encontraron y se cerró:
- Servidor: revisión MEDIUM-1/2 y LOW-1, auditoría H1 (olvido de la anotación en caminos de error), y re-revisión
  LOW-A, LOW-B e INFO-1. Los cierran R9a, R9b y R9c.
- Cliente: revisión MEDIUM-1 y LOW-1..4, y las observaciones de la auditoría (anuncios por tic, sesión cambiada,
  cursor). Los cierran R10a, R10b y R10c.

Los restos aceptados están en `docs/improvements.md` §48l, y la prueba inestable `test_artwork_fetch_step2` (pasa
3 de 3 sola, falla bajo carga) en §48k.9.

**Baterías, medidas por el orquestador:**
- Servidor, `tests/unit tests/architecture`: **7493** pasadas.
- Servidor, integración completa: **2686 pasadas y 1 saltada** (2:08:26), con el árbol en `8f4b21fd`.
- Cliente: `flutter analyze` limpio; las pruebas de la cola y de la ficha, en verde.

**Rebuild (autorizado por el owner):**
- Imágenes anteriores guardadas como `melora-api:pre-m24c4` y `melora-worker:pre-m24c4`.
- `alembic_version` = `0067_queue_admin_writes`.
- `max_parallel_jobs` 2, `per_user_slot_share` 0,5, `start_interval_ms` 20000.
- `MELORA_WORKER_SLOTS` = 4.
- La api está `healthy`.

#### Recorrido §4.5

**En la instancia real (`melora`):** la cola estaba vacía (las 184 pistas de joel, disponibles), así que no había
fila que tocar.
- **Visto en pantalla:** la cola vacía en el emulador y en escritorio.
- **Medido por la API como joel:**
  - la ficha de joel da **200** con `jobs: []`;
  - una cuenta inexistente da **404** `users.not_found`.

**En el banco** (`melora_ci`, api y worker temporales en el puerto 8001, con `bench_on.sql`): en `melora` las
descargas tardan unos 3 s y el planificador las espacia 20 s, así que no daría tiempo a ver nada. Se pausó la cola
para dejar trabajos en espera y se reanudó con capturas seguidas.

| Escenario | Móvil (emulador) | Escritorio (D05) |
|---|---|---|
| Tocar una cuenta abre su ficha | **Visto:** 05 abre con 4 en cola | **Visto:** el panel abre al lado de la tabla y los ajustes bajan (D-351) |
| La barra avanza en vivo | **Visto:** indeterminada → 8 % → 85 % | **Visto:** 91 % y luego la siguiente al 65 % |
| Pista de dos cuentas en las dos fichas, sin marca | **Visto:** la misma fila en las dos. **Medido:** el mismo `job_id` en los dos `GET` | **Visto:** la fila del admin se va al terminar la pista compartida |
| Al vaciarse, vuelve a la lista | **Visto:** vuelve con «scratch-admin has no downloads left.» | **Visto:** el panel se cierra solo y los ajustes vuelven a su sitio. El aviso no cayó en ninguna captura |
| La X cierra el panel | — | **Visto** |
| Un Listener recibe 403 | **Medido:** 403 `auth.permission_denied` | — |

Al acabar:
- el emulador y el escritorio vuelven a `10.0.2.2:8000` / `localhost:8000` como joel;
- el banco se desmonta, con sus volúmenes, y `melora_ci` vuelve a 2 | 0,5 | 20000 | 0,25;
- se borran las credenciales temporales.

**Observado y no tocado:** en móvil, mientras el job aún no tiene progreso, la barra es indeterminada y dice
«Progress not known yet». Es el comportamiento especificado.
