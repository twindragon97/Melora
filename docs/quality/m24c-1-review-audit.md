### M24c-1 · Vista de la cola y tiempo real admin (2026-11-10)

Especificación: `docs/specifications/m24c-downloads.md` §1. Decisiones: D-343, D-344, D-345 y D-346.
Migración: **0066** (`melora_scheduler`), aplicada a `melora` en el rebuild del 2026-11-10.

**Piezas de M24c-1a** (el `GET` y la pantalla con relectura):

| Pieza | Commit | Qué es |
|---|---|---|
| S1 | `3569dab0` | `GET /admin/downloads/queue` |
| I1 | `35fd3ede` | integración del `GET` |
| R1 | `f10886d2` | cifras sin historial |
| C1a | `3ebf7823` | pantalla móvil |
| R2 | `764dce16` | `no-store` por prefijo |
| C1b | `beae705e` | escritorio |
| R3 | `db54fb00` | ajustes del servidor |
| R1c | `46cc638b` | arreglos del cliente |
| C1c | `9ec649be` | sección «Administration» de la barra lateral (D-346) |
| R1d | `0ab6bf4b` | arreglos del cliente |
| R1e | `2ebb8b80` | arreglos del cliente |
| R1f | `e5cb6b0e` | la recarga no arrastra la cola de otra sesión |
| R1g | `07c19a60` | cada lectura lleva su sesión |
| R1h | `1d3911c3` | la última buena y la fila del perfil, solo de la sesión actual |

**Piezas de M24c-1b** (el tiempo real):

| Pieza | Commit | Qué es |
|---|---|---|
| S2a | `764298d5` | migración 0066 y escucha |
| I2 | `05dcaa52` | integración del trigger |
| S2b-1 | `7cc5a0cf` | registro de interés, 90 s |
| R2a | `b833ba65` | relectura del permiso tras anotar |
| R2b | `6d0ca7da` | vaciado al reconectar y `session.revoked` |
| R2c | `a0f5e8ac` | relectura con rol y estado frescos (`load_current`) |
| R2d | `ea2b09ff` | vaciado también en la primera suscripción |
| I3 | `35757050` | integración de `load_current` |
| S2b-2a | `9d3aa017` | hub de admin |
| S2b-2b | `060c21ed` | cableado en `HubRegistry` y `lifecycle` |
| R3a | `d167fa4d` | el hub sobrevive a un fallo de entrega |
| S2b-3a | `0ef40324` | hub de usuario por contenido |
| S2b-3b | `bbcf98d1` | agrupador de `melora_scheduler` a 1 s |
| R2e | `e0c85c36` | guarda común y relectura que falla cerrado |
| R3b | `394705de` | el alta con la misma versión no se traga el cambio |
| I4 | `c415ed5f` | integración extremo a extremo |
| C2a | `24204631` | el cliente lee el evento |
| C2b | `d079bc1b` | la pantalla en vivo |
| R4a | `eff8806d` | pruebas y retoques de C2b |

**Revisión y auditoría.**

Todas las piezas tienen las dos, incluidas R1h, I2 e I3, que llegaron al cierre sin ellas. Lo que sí encontraron:
- **Re-auditoría de R2a (M1):** la relectura usaba el rol de la sesión, que podía estar obsoleto. Lo cerró R2c.
- **Arranque (R2d):** los avisos anteriores al primer `LISTEN` se perdían.
- **Hub muerto por una excepción al entregar:** lo cerró R3a.
- **`_read_and_announce` con la misma versión:** escondía cambios a los suscriptores que ya estaban. Lo cerró R3b.
- **Re-revisión de R1f:** encontró una regresión, el sello vacío cuando la primera respuesta es 503. La cerró R1g, y R1h pasó su re-revisión.

Los huecos aceptados están en `docs/improvements.md` §48h y §48i.

**Baterías, medidas por el orquestador:**
- servidor unitarias más arquitectura: 7338 pasadas y 3 saltadas;
- servidor integración completa: **2652 pasadas y 1 saltada**, en 1:53:48, con 0066 aplicada a `melora_ci`;
- cliente: `flutter analyze` limpio y 4377 pruebas pasadas.

**Rebuild (autorizado por el owner):**
- Las imágenes anteriores quedan guardadas como `melora-api:pre-m24c1` y `melora-worker:pre-m24c1`.
- La api aplicó `0065 -> 0066` a `melora`: `alembic_version` da `0066_scheduler_notify` y el trigger `tr_acquisition_scheduler_notify` existe.
- La api quedó `healthy` y el worker sin reinicios.

#### Recorrido §1.8

**Procedimiento.** En `melora` las cuentas de prueba (`m24a3-*`) están deshabilitadas, y §1.8.3 prohíbe sembrar el freno allí. Por eso los escenarios 1, 2, 3 y 5 se hicieron sobre una **api temporal**:
- misma imagen reconstruida;
- `MELORA_DB_NAME=melora_ci`, en el puerto 8001, sin worker, con volúmenes propios y un Owner de prueba;
- la definición está en `scratch-compose.yml` del scratchpad, no en el repositorio.

Los jobs y el freno se sembraron por SQL en `melora_ci`. Cada script abortaba si `current_database()` no era `melora_ci`. Los avisos salen de los triggers, así que sembrar recorre la misma cadena trigger → `LISTEN` → hub → cliente que una petición real.

Al terminar se retiraron el contenedor y sus volúmenes, y `melora_ci` volvió a quedar vacía y sin freno. En `melora` solo se hicieron lecturas y el rebuild.

| # | Criterio | Resultado |
|---|---|---|
| 1 | Dos cuentas; pista compartida | **PASA.** Bohemian Rhapsody descargando para `scratch-admin` y `scratch-oyente` cuenta **1** en Downloading y sale bajo las dos (2 jobs y 1 job). |
| 2 | El Listener pide; cambia sin tocar, ≤ 2 s | **PASA.** Commit a las 12:58:23.48 UTC. El evento llegó al stream admin a las 23.53 (unos 40 ms después). La pantalla mostraba Queued 2 y «scratch-oyente · 2 jobs» en el primer volcado tras el commit (≤ 0,3 s). |
| 3 | Freno: nota ámbar con hora local y motivo; al vencer | **PASA.** «Slowed down until 13:00 — YouTube rate limit» apareció en vivo al sembrar. Al vencer pasó a `recovering` («Downloading one at a time for a while»). Al quitar el freno, la nota desapareció en el primer volcado. *No se midió el instante del paso a `recovering`: adb se cayó justo al vencer.* |
| 4 | Cola vacía | **PASA** en la instancia real: marco 08, y «Retry failed jobs» con «No failed downloads» y deshabilitado. |
| 5 | Listener: 403 y ningún evento admin | **PASA.** El `GET` da `403 auth.permission_denied`. En el mismo intervalo del escenario 2, con un admin registrado que **sí** recibió `admin.downloads_queue.changed`, el stream del Listener recibió su `downloads.changed` y **0** eventos admin. |
| 6 | Escritorio: barra lateral → D01 | **PASA.** Se hizo con el owner fuera del PC: el primer intento se detuvo porque las pulsaciones sintéticas competían con su teclado. Build Debug de Windows contra `localhost:8000`, sesión de `joel`. «Administration → Download queue» abre la vista de escritorio dentro del marco (barra lateral, panel derecho y reproductor), con su entrada marcada. Muestra el título, la etiqueta ADMIN, las tarjetas Downloading/Queued/Failed a 0 y dos columnas: «Jobs by account», con «The server queue is empty», y «Queue settings», con «Retry failed jobs» deshabilitado. Las 11 pruebas de `desktop_sidebar_admin_test.dart` pasan. |

Las capturas están en el scratchpad de la sesión (`shots/`): `e4_vacia`, `e1_cola`, `e3_freno` y `e3_vencido`.
