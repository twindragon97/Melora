# M25 · P8 — La pantalla de Almacenamiento (ficha de implementación)

Escrita el **2026-11-25**, antes de encargar nada, por la misma razón que la de P7: lo que el cliente parsea tiene que
estar fijado antes de que nazca la pantalla, porque **el coste de equivocarse aquí no es el endpoint, es la pantalla**.

Todo lo que sigue sale de **mediciones hechas hoy sobre el código**, no de gusto propio. Donde algo es decisión mía va
dicho como mía; donde es del owner lleva su ficha `D-NN`.

## 0. Lo que ya existe, medido (y por qué cambia el reparto)

`MeloraClient/lib/features/admin/admin_storage_view.dart` **ya existe**, 578 líneas, de M24b C2. No se crea una
pantalla: se le añade un bloque.

- Tiene **tres bloques independientes** con su provider y su estado de error cada uno: Disk
  (`/admin/status/storage`), Library (`/server/stats`) y Last.fm cache (`/admin/status/lastfm-cache`). Si uno falla
  los otros se pintan.
- Mientras un bloque espera dice **«Measuring…»**, que no se parece a un fallo ni a un valor; un fallo deja marca
  persistente con **«Try again»** en el propio bloque, que vuelve a pedir **sólo** ese bloque. **El bloque de copias
  copia ese patrón exacto; no se inventa otro.**
- **En escritorio se pintan los mismos bloques**, sólo en dos columnas (`:58-71`). O sea que el escritorio **no** es un
  caso aparte: el bloque de copias es un **cuarto bloque** en las dos shells.

  Esto **no contradice** la frase del plan de M25 «el escritorio no dibuja copias»: aquella hablaba del segmento
  «Copias» de la **barra segmentada** (B06), que es otra cosa y está fuera por D-358.2.

El prototipo marca el marco `admStorage` con **`isAdmin: true`**, así que es pantalla de administración y cuelga del
hub de servidor, filtrada por permiso como las demás (`server_admin_entries.dart:90-102`).

## 1. Alcance

**Dentro:**

1. La fila **«Última copia»** con el estado de salud.
2. La fila de la **copia nocturna, de solo lectura** (D-400).
3. Los **dos avisos**: `lastfm_purge_pending` y `not_counted` (D-401).
4. El botón **«Back up now»**, con las **catorce** respuestas de §2.3.

**Fuera, y no se reabre:** la **barra segmentada** del prototipo con los trozos «Música / Portadas / Copias». El owner
eligió en **D-358.2**, contra mi recomendación de entonces, *«sólo libre y total del volumen»*. P8 no la reintroduce ni
pide tamaños de copia al servidor.

**Fuera también, medido:** **«disco externo»**. El prototipo lo escribe, pero el servidor no sabe qué hay detrás de su
punto de montaje; pintarlo sería inventar un hecho del sistema.

## 2. El contrato que el cliente parsea

### 2.1 `GET /api/v1/admin/status/backup`

Permiso **`Permission.SERVER_STATUS_READ`**, `include_in_schema=False`. Hermano de
`/api/v1/admin/status/security-journal`.

**200**, campos que **hoy existen** (medidos en `routes/admin_backup.py:110-120`):

| campo | forma |
|---|---|
| `state` | uno de los **siete** literales de §2.2 |
| `last_backup_at` | instante ISO o `null` |
| `attempt_started_at` | instante ISO o `null` (`null` si no hay marca **o si es ilegible**; en ese segundo caso `state` es `mark_unreadable`) |
| `retained_count` | entero |
| `retention_limit` | entero (`RETAINED_BACKUP_COUNT`). **Va con el anterior:** `retained_count` a solas no dice nada al operador, así que la pantalla escribe «3 de 7» |
| `not_counted` | lista, cada elemento con su nombre de directorio y su etiqueta de motivo. **Viene recortada** |
| `not_counted_total` | entero, la cuenta **completa** (puede ser mayor que `len(not_counted)`) |
| `lastfm_purge_pending` | `true` / `false` / **`null`** — `null` es «no se pudo comprobar» |

**Tres claves NUEVAS que añade S1** (D-400):

> **CORRECCIÓN (2026-11-25, tras la revisión).** La tabla de arriba decía «campos que **hoy existen** (medidos en
> `:110-120`)» y listaba **siete** de **ocho**: me faltaba `retention_limit`. Y aquí decía «**dos** campos nuevos»
> para **tres** claves. Las dos cifras las escribí como medidas sin contarlas, que es la misma clase de defecto que
> este milestone lleva persiguiendo todo el día. El coste real no fue la cifra: el modelo del cliente nació **sin
> `retention_limit`**, y la revisión lo encontró porque leyó el `return` en vez de creerse mi tabla.

| campo | forma | por qué |
|---|---|---|
| `nightly_enabled` | booleano | el estado real de `MELORA_NIGHTLY_BACKUP_ENABLED` |
| `nightly_run_hour` + la zona | la hora fija y el nombre de la zona | `NIGHTLY_HOUR = 3` (`backup/nightly.py:50`) es constante por D-393, pero la **zona** es configurable (`MELORA_BACKUP_TIMEZONE`, por omisión UTC). Un «03:00» escrito a mano en el cliente **mentiría** en cuanto el owner cambie la zona |

**Que esos dos campos no pueden mentir, medido:** `MELORA_NIGHTLY_BACKUP_ENABLED` se define en el servicio **`api`**
(`docker-compose.yml:278`) y el planificador vive en **`app.py:1823`** — el **mismo proceso** que sirve esta ruta.

**Ninguna ruta absoluta en el cuerpo.** Nombres de directorio sí; rutas del host, no.

**503 `backup_status_unavailable`** con `Retry-After` si no se puede leer el directorio.

### 2.2 Los siete estados, literales

Medidos en `backup/failure_mark.py:63-70` (`BackupHealthState`). **Se parsean por este nombre exacto:**

`not_configured` · `never_run` · `in_progress` · `failed` · `ok` · `mark_unreadable` · `mark_in_future`

Precedencia y significado, de su propio docstring (`:179-189`) — importa porque el texto de la pantalla cambia:

1. `not_configured`: sin contraseña no ha corrido nada **ni puede correr**.
2. `mark_unreadable`: **no se sabe** cuándo fue el intento. Va antes que `in_progress`: hasta que una pasada reescriba
   la marca no hay que afirmar nada.
3. `never_run` / `ok` sin marca: una copia buena anterior a este despliegue es `ok`.
4. `mark_in_future`: antes de la resolución, porque un reloj adelantado no puede fabricar un `ok` eterno.
5. `ok`: resuelta, **aunque la clave esté tomada**.
6. `in_progress`: marca sin resolver y clave tomada. **Una espera nunca se parece a un fallo** (`ui-feedback.md` 4).
7. `failed`: marca sin resolver y clave libre. **El único estado que alarma.**

### 2.3 `POST /api/v1/admin/backups` — las respuestas, todas

Permiso **`Permission.SERVER_MAINTENANCE_RUN`**. Asíncrono: **202** y el cliente **sondea** el estado.

| situación | HTTP | `code` | ¿la pantalla ofrece «reintentar»? |
|---|---|---|---|
| arranca | **202** | — (`status: started` + `started_at`) | no hace falta: se sondea |
| clave 15 ocupada | **409** | `backup.busy` | **sí**, cuando termine la otra |
| restauración en curso | **409** | `backup.restore_pending` | **sí**, cuando termine |
| sin contraseña de copia | **409** | `backup.not_configured` | **NO**: no se arregla esperando. Es trabajo del owner en su `.env` |
| último **intento** < 1 h | **409** | `backup.too_recent` | **sí, más tarde**: usa `next_allowed_at` y `retry_after_s`. El texto dice que **el intento pudo no dejar ninguna copia** |
| última **copia buena** < 1 h y la marca no acota más | **409** | `backup.too_recent` | **sí, más tarde**: igual, con el texto que habla de **la copia** |
| no se pudo comprobar `restore-pending` | **503** | `backup.restore_unverifiable` | **no**: hay que arreglar el volumen |
| fallo de E/S al leer la marca | **503** | `backup.interval_unverifiable` | **no**: el **volumen de instancia** |
| el lector de la copia buena falla **y** no queda marca utilizable | **503** | `backup.interval_unverifiable` | **no**: el **volumen de copias** |
| un **DIRECTORIO** ocupa el nombre de la marca | **503** | `backup.interval_unverifiable`, detalle propio | **no**: lo retira el operador |
| no se pudo **escribir** la marca | **503** | `backup.attempt_mark_unwritable` | **no**: el volumen de instancia no acepta escrituras |
| base caída al leer la copia buena, sin marca utilizable | **503** | `unavailable` | **sí**: transitorio |
| no se pudo escribir el **apunte** de auditoría | **503** | `unavailable` | **sí**: transitorio |
| la pasada **falla** dentro de la ventana | **500** | `backup.failed` | **no con el mismo botón**: hay que mirar por qué |

**Una marca con fecha futura o con contenido basura NO aparece aquí a propósito:** ya **no** da 503. Se descarta como
referencia y la pulsación aceptada —cuya pasada reescribe la marca— es la cura.

### 2.3 bis La columna «¿reintentar?» mezclaba dos cosas (decisión mía, 2026-11-25)

La columna de arriba dice sólo si cabe ofrecer **«Try again»**, y **no** decía si el botón normal también desaparece.
C3b la implementó quitando los dos, y al preguntarlo vio bien el problema: en los tres 503 de volumen eso deja al
operador **sin salida dentro de la pantalla**, teniendo que salir y volver —y perdiendo la marca que le dice qué
arreglar—.

La causa es que la columna aplana dos casos distintos. **«No se arregla esperando» no es «no se arregla nunca»**, y el
criterio que los separa es **si pulsar puede llegar a servir de algo**:

| caso | «Try again» | ¿sigue el botón «Back up now»? | por qué |
|---|---|---|---|
| `restore_unverifiable`, `interval_unverifiable`, `attempt_mark_unwritable` | **no** | **sí** | la cura es una acción del operador en el volumen; **hecha esa acción, pulsar es lo correcto** |
| `not_configured` | no | **no** | la contraseña se lee del entorno **al arrancar**, así que ponerla **exige reiniciar**; un botón no podría funcionar nunca |
| `failed` | no | **no** | §2.3 lo dice: «no con el mismo botón, hay que mirar por qué» |

«Try again» insinúa que esperando se cura, y en los tres primeros es falso; el botón normal no insinúa nada. La marca
persistente **se queda en los cinco casos**.

**Corrección tras el re-cierre (2026-11-25):** esta tabla cubre los **nueve códigos conocidos** y la revisión encontró
que dejaba fuera el caso que más la necesitaba. Un fallo que el cliente **no reconoce** —un `code` nuevo, un estado
HTTP inesperado, un **403** por permiso revocado en el servidor— no llevaba «Try again» ni botón, o sea **el mismo
callejón sin salida que esta tabla existe para quitar**. Arreglado: también conserva el botón.

El criterio, dicho de la forma que no se puede aplanar: **los casos sin controles son una lista explícita** de «pulsar
no puede servir nunca», y **algo desconocido no está en ella por definición**.

### 2.3 ter Hueco conocido: una pasada que acaba saltada **después** del 202

Medido en `admin_backup.py:384-408`: `start()` crea la tarea y espera `GATE_WINDOW_SECONDS = 3.0`. Si la tarea sigue
viva, responde **202**. Como una copia real dura **minutos**, el 202 es el **camino normal**, no un caso raro.

Si la pasada acaba luego en un estado **saltado** (por ejemplo la clave se ocupó pasados esos 3 s), el servidor lo deja
en **`last_manual_result_in_memory`**, y su propio comentario dice que *ahí* es donde debe mirar el cliente que recibió
un 202. **La pantalla no lee ese campo.**

**CERRADO el mismo día (D-402, decisión del owner).** Lo dejé escrito aquí como hueco abierto y pregunté; el owner
decidió cerrarlo, con su propia regla de `ui-feedback.md` como motivo: pulsar algo y no recibir respuesta es lo que
pidió quitar en M15.

**No hizo falta tocar el servidor:** el campo ya viajaba en el cuerpo (`admin_backup.py:725-726`). Y cerrarlo convirtió
en útil el `started_at` del 202, que estaba expuesto **sin usar**: el servidor sustituye el recuerdo **antes** de crear
la tarea (`:388-391`) y lo conserva al acabar (`:418`), así que la **igualdad de instante** identifica la pasada y
evita atribuir a esta pulsación el resultado de la anterior.

**Límite conocido que esto deja, y es la consecuencia de no mentir:** el aviso se pierde si se sale de la pantalla y se
vuelve, porque el instante del 202 vivía en el widget. Un recuerdo que no se puede atribuir **no se pinta**, que es
preferible a atribuirlo mal.

## 3. Lo que la pantalla hace con eso

### 3.1 La fila de la nocturna (D-400)

Se dibuja con `nightly_enabled` y la hora+zona del servidor. **No se puede accionar**, y el texto secundario dice que
se cambia en el entorno. Mismo patrón que D-358.3 (nombre del servidor).

**No se dibuja como un interruptor apagado y desactivado**: eso se lee como «está apagado» o como «la app está rota».
Es una fila de estado, como las de solo lectura que ya hay.

### 3.2 Los dos avisos (D-401)

Los dos en este bloque.

- `lastfm_purge_pending` en `true`: aviso de que hay un **borrado obligado por los términos de Last.fm** pendiente. Su
  texto tiene que **explicarse solo**, porque aparece en una pantalla que no es la de su proveedor.
- `lastfm_purge_pending` en **`null`**: es **«no se pudo comprobar»**, y no se pinta ni como `true` ni como `false`.
- `not_counted` no vacío: los directorios que **no cuentan como copia buena**, con su motivo. **Y se usa
  `not_counted_total`, no el largo de la lista**, porque la lista viene recortada: decir «3» cuando hay 40 es mentir.

## 4. Las trampas, medidas, que tienen que ir escritas en los encargos

Van aquí porque **todas son errores que el cliente cometería por sentido común** y sólo se evitan sabiendo el dato.

1. **No comparar instantes en el cliente para saber si la copia terminó.** La marca de intento se escribe con
   **microsegundos** y el nombre del directorio de copia está truncado a **segundos**, así que
   `last_backup_at >= attempt_started_at` **puede no cumplirse nunca** aunque todo haya ido bien. El servidor ya
   resuelve esa comparación con `MANIFEST_NAME_TOLERANCE`. **El cliente termina por `state`, nunca por aritmética de
   fechas.**
2. **El sondeo lo guía `state == in_progress`, no «yo pulsé».** Se puede entrar en la pantalla con una **nocturna** ya
   en curso, y entonces hay que mostrar progreso sin que nadie haya pulsado nada.
3. **El sondeo termina, y por qué:** `in_progress` es «marca sin resolver **y clave tomada**», y la clave 15 es un
   *advisory lock* de Postgres, que **se suelta cuando muere la sesión que lo tiene**. Un `in_progress` huérfano no
   puede quedarse: pasa a `failed` solo. Así que no hace falta un tope de intentos para evitar un sondeo eterno.
4. **El sondeo se cancela al salir de la pantalla.**
5. **Rama por defecto visible** para un `code`, un `state` o una etiqueta de `not_counted` **desconocidos**. Un
   servidor más nuevo que el cliente instalado no puede dejar la pantalla en blanco ni mostrar un hueco — es
   exactamente el defecto de `aditivo-no-basta-si-el-parser-discrimina`.
6. **Dos permisos distintos, no uno:** el bloque se pinta con **`serverStatusRead`**; el **botón** necesita
   **`serverMaintenanceRun`**. Precedente medido: `admin_providers_view.dart:944`.
7. **`backup.not_configured` no lleva «Try again».** Es el único 409 que no se arregla esperando, y ofrecer el botón
   sería ofrecer algo inútil.

## 5. `ui-feedback.md`, aplicado a este bloque

Obligatorio leer `docs/architecture/ui-feedback-guide.md` §3 y cumplir su lista antes de entregar.

- **«Back up now» responde en ≤ 100 ms en el propio control**, aunque el 202 tarde.
- **Una copia en curso no se puede parecer a una pausa ni a un fallo** (es el estado `in_progress`, y es la regla 4).
- **Un fallo deja marca persistente**, no un aviso que se va.
- Nada de revertir en silencio: si el 202 no llega, el control vuelve con marca.
- Accesibilidad: anunciar los cambios de estado, no depender sólo del color, y parar las animaciones con
  `disableAnimations` **y** `reduceMotion`.

## 6. Reparto en piezas

Una pieza por encargo, por `.claude/rules/agent-boundaries.md`. **S1 y C1 pueden solaparse** (subtrees distintos, es
la excepción acotada de `model-policy.md` 7); C2 va tras C1 y **C3 tras C2**, porque tocan el mismo fichero.

| pieza | agente | qué |
|---|---|---|
| **S1** | `server-engineer` | los dos campos de la nocturna en el cuerpo del 200, más sus **unitarias** |
| **C1** | `flutter-client-engineer` | repositorio, modelo `fromJson` y provider del GET, probados con **cuerpos reales** del servidor: los siete estados, `lastfm_purge_pending` en `true`/`false`/`null`, `not_counted` con `not_counted_total` mayor, y el 503 |
| **C2** | `flutter-client-engineer` | el bloque de **lectura** (última copia, fila nocturna, dos avisos) en un **fichero nuevo**; `admin_storage_view.dart` sólo recibe la línea de inserción |
| **C3** | `flutter-client-engineer` | **«Back up now»**: las catorce respuestas de §2.3 y el sondeo |
| **T1** | `test-verifier` | la integración, después, con el código puesto |

**Las pruebas de C1 van con formas reales**, no con mapas escritos a mano: una fila inventada que el servidor no emite
produce una prueba vacua (es el CF6 de M20, en `pruebas-con-formas-reales`).

**Re-cierre obligado:** todo esto es código **posterior** a las puertas de revisión y auditoría de la ronda 16, así que
su diff vuelve a pasar por `code-reviewer` y `security-auditor` antes de cualquier APROBADO
(`.claude/rules/milestone-gates.md`).

## 7. Lo que C1 ya entregó (commit `556b250d`) — C2 y C3 parten de aquí

Escrito para que las piezas siguientes **no lo re-deriven**: leer cuesta turnos, y es la causa medida de los encargos
que se quedan sin presupuesto.

- Provider: **`backupStatusProvider`**, `FutureProvider.autoDispose<BackupStatusResult>`. **Se reintenta y se sondea
  con `invalidate`.** Sin sesión devuelve `BackupStatusFailure()`.
- **`sealed BackupStatusResult`** con dos casos: `BackupStatusApplied(status)` y `BackupStatusFailure({int? statusCode})`,
  este con el getter **`isUnavailable`** (`statusCode == 503`). Todo fallo —excepción de red, 503, 403, cuerpo que no
  cumple el contrato— llega como `BackupStatusFailure`.
- Modelo **`BackupStatus`**: `state`, **`rawState`**, `lastBackupAt`, `attemptStartedAt`, `retainedCount`,
  `notCounted`, `notCountedTotal`, `lastfmPurge`, `nightlyEnabled`, `nightlyRunHour`, `nightlyTimezone`.
  **Los tres de la nocturna son nullable** a propósito, por si el servidor es anterior a ellos.
- **`BackupHealthState`**: los siete literales **más `unknown`**. **C2 necesita rama por defecto para `unknown`**, y
  `rawState` conserva el texto para poder decirlo.
- **`LastfmPurgeState { pending, notPending, unverifiable }`**. `unverifiable` es el `null` del servidor y es un caso
  propio: **no se pinta como «no hay nada pendiente»**.
- **`BackupNotCounted`** con `name`, `reason` (enum) y **`rawReason`**. Los ocho motivos, **verificados uno a uno contra
  `retention.py`**: `unreadable`, `future_name`, `manifest_unreadable`, `manifest_instant_format`,
  `instance_id_mismatch`, `started_at_not_name`, `dump_missing_or_wrong_size`, `finished_at_incoherent`.
- El campo de la zona se llama **`nightly_timezone`** en el cuerpo (medido sobre el servidor, no supuesto).

**Lo que escribí aquí como trampa nueva era FALSO, y lo corrijo en el sitio.** Dije que el `name` de `not_counted`
puede llegar con **saltos de línea o caracteres de control** y que así rompería la fila. Medido ejecutándolo: el
servidor lo pasa por **`display_name`** (`admin_backup.py:79-89`), que hace `ascii(name)[1:-1]`, así que un salto de
línea real llega como los **dos caracteres** `\` y `n`, y los controles como `\x07`. Además se acota a **80** más `...`.

Leí el aviso del docstring de `UncountedBackup` y **no la línea que lo cumple** — el mismo error que hoy ya cometí dos
veces: verificar la conclusión y no el mecanismo.

**Lo que de verdad hay que acotar es el ANCHO:** el nombre puede traer 80 caracteres con barras invertidas literales.
Así que `maxLines: 1` con elipsis sigue bien, por el motivo correcto. Y el saneado del cliente se queda **como defensa
de frontera** —el cliente no puede comprobar que el servidor saneó—, que es lo que `code-style.md` pide validar en los
límites del sistema; lo que **no** se queda es una prueba que alimente un salto de línea real, porque sería una prueba
de una entrada que el servidor no puede emitir.
