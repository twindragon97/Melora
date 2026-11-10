### M24c-2 · Pausa global de la cola (2026-11-10)

Especificación: `docs/specifications/m24c-downloads.md` §2. Decisiones: D-343 (P12), D-344 y D-345.
Migración: **0067** (`0067_queue_admin_writes`). Se aplicó a `melora` en el rebuild del 2026-11-10.

**Servidor:**

| Pieza | Commit | Qué es |
|---|---|---|
| S3a | `84788ce2` | 0067: `admin_paused_by` sin FK, CHECK 1..4 y `GRANT UPDATE` por columna; ajuste de 4 pruebas con valores > 4 |
| S3b-1 | `8c08b1c0` | `PUT`/`DELETE /admin/downloads/queue/pause`, auditoría estricta y 503 |
| S3b-2 | `2dfe84f7` | el `GET` devuelve `paused_by` |
| R5a | `dabc7108` | relectura del actor dentro de la transacción y causa del 503 en el log |
| S3b-3 | `81ab05cd` | borrar a quien pausó deja el uuid nulo como marca de cuenta borrada |
| I5a | `832ff655` | integración de la pausa (9 casos) |
| I5b | `e1906598` | el Listener ve la pausa en vivo por el stream |
| R5b | `f11d385f` | el borrado avisa por `melora_scheduler` al marcar la pausa |
| I5c | `22bb3db2` | integración de ese aviso, degradación del actor y reseteos |

**Cliente:**

| Pieza | Commit | Qué es |
|---|---|---|
| C3a | `86daf08c` | datos y estado: optimista, revertido con error persistente y sello de sesión |
| C3b | `615ff047` | interruptor con hoja 03 o diálogo D03 |
| C3c | `572da0c6` | nota azul 04/D04 y «paused by … at …» |
| R6a | `4ff5b8a4` | la confirmación se suelta por secuencia, no por reloj; autoDispose |
| R6b | `22cf5719` | oculto sin `downloads.queue.manage`, bloqueado en vuelo, un solo anuncio |
| R6c | `3da47288` | un evento atrasado no revierte en silencio |
| R6d | `a9aa3eb7` | no se relanza la lectura si ya hay una en vuelo |

**Revisión y auditoría.** Cada tramo tiene las dos, también los arreglos: primera ronda, re-revisión y re-auditoría,
y una ronda final sobre `a9aa3eb7`, `f11d385f` y `22bb3db2`. Todas dan PASS. Lo que encontraron y se cerró:
- **Auditoría B1:** hueco entre la guarda y la escritura. Lo cerró R5a.
- **Auditoría B2 y revisión H1:** faltaba la limpieza al borrar. Lo cerró S3b-3.
- **Revisión H2:** con NULL, «cuenta borrada» era imposible. Se resolvió con el uuid nulo (`fdc57236`).
- **Re-revisión del servidor:** borrar a quien pausó no avisaba en vivo. Lo cerró R5b.
- **Revisión del cliente:**
  - estado falso hasta 30 s;
  - control visible sin `manage`;
  - toque perdido;
  - doble anuncio;
  - error que sobrevivía a la pantalla.

  Lo cerraron R6a y R6b.
- **Re-revisión del cliente:** un evento anterior al COMMIT revertía en silencio. Lo cerró R6c.
- **Re-auditoría de R6c:** ráfaga de GET. La cerró R6d.

Los huecos aceptados están en `docs/improvements.md` §48j.

**Baterías, medidas por el orquestador:**
- Servidor, `tests/unit tests/architecture`: 7386 pasadas y 3 saltadas.
- Servidor, integración completa: **2662 pasadas y 1 saltada** (2:10:54), con la 0067 en `melora_ci` y el árbol en
  `e1906598`. Lo posterior (R5b, I5c) se midió por ficheros: los 8 tocados dan 90/90.
- Cliente: `flutter analyze` limpio y **4451** pruebas pasadas.

**Rebuild (autorizado por el owner):**
- Las imágenes anteriores quedan como `melora-api:pre-m24c2` y `melora-worker:pre-m24c2`.
- `alembic_version` = `0067_queue_admin_writes`.
- `max_parallel_jobs` sigue en 2.
- La api está `healthy` y el worker arriba.

#### Recorrido §2.8

Se hizo en la instancia real (`melora`), con el emulador como joel, más una segunda sesión de joel por consola, que
hace de «otro dispositivo». El owner autorizó:
- quitar y volver a poner su pausa propia, que tenía puesta desde el 28-10;
- retener 15 s la fila del planificador para el escenario 6.

Para las pruebas se descargaron dos pistas reales: «That's the Way (Remaster)» y «All My Love (1990 Remaster)». Una
tercera, «Kashmir (Remaster)», arrancó al pedirla porque una petición nueva nace activa aunque haya pausa propia
(D-234).

| # | Criterio | Resultado |
|---|---|---|
| 1 | Hoja 03; «Cancel» no cambia; pausar ⇒ interruptor ≤ 100 ms, nota azul y «paused by» | **PASA.** «Cancel» no cambió nada (servidor `paused: false`). La captura ~25 ms después de «Pause downloads» ya muestra el interruptor encendido, la nota y «paused by joel at 19:14» (hora del emulador, en UTC). |
| 2 | Lo que descarga termina; no empieza nada nuevo | **PASA.** Con la cola pausada (y la pausa propia quitada), la pista pedida siguió en cola más de 2 min con «Downloads are paused by the administrator»: `downloading` 0, `queued` 1. No había ninguna descarga en curso para comprobar que termina; eso lo cubren las pruebas de la reclamación. |
| 3 | El otro dispositivo ve el cambio en sus filas sin refrescar | **PASA.** Con Downloads abierta en el emulador y la fila en «paused by the administrator», al reanudar desde la consola la fila pasó a «Downloading» en ~1 s sin tocar nada. El sentido contrario (la fila pasa a pausada) lo cubre `test_admin_queue_pause_realtime.py`. |
| 4 | Un segundo admin ve el cambio en vivo | **PASA.** La sesión de consola, anotada con un `GET`, recibió `admin.downloads_queue.changed` 25 ms después de la pulsación en el emulador. |
| 5 | Reanudar no pregunta; las descargas arrancan solas | **PASA.** Al apagar el interruptor no salió ninguna hoja y la nota desapareció. En la primera consulta, 9 s después (la espera incluye el arranque del script de consulta), la pista ya estaba `downloading`, y terminó a los pocos segundos. |
| 6 | Fallo de la base ⇒ el interruptor vuelve con marca de error persistente | **PASA.** Con la fila retenida 15 s, el interruptor se encendió en optimista (deshabilitado mientras estaba en vuelo). Al agotarse el `lock_timeout` (503) volvió a apagado, con «The server is busy right now. Try again in a moment.», que seguía visible 17 s después. No se auditó nada y la cola no quedó pausada. |
| 7 | La auditoría muestra «paused» y «resumed» con el actor y sin más cuentas | **PASA.** `downloads.queue.paused` y `downloads.queue.resumed`, actor joel, sin objetivo. Hay dos de cada en la base; el intento fallido del escenario 6 no dejó entrada. Detalle: la app pinta el identificador en bruto, como ya hace con las acciones de catálogo; se anota en mejoras §48j. |

**Estado final:** la cola no está pausada, la pausa propia de joel está puesta de nuevo, el emulador está cerrado y
las credenciales de consola están borradas del scratchpad.

Capturas en el scratchpad de la sesión (`shots/m2_*`).
