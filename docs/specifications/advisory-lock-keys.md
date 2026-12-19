# Registro central de claves de advisory lock

Fecha: 2026-09-12 (actualizado 2026-10-22, M15) · Estado: **vivo**. Este documento se actualiza cada vez que un módulo empieza a usar un advisory lock.

## Por qué existe

Cuatro ADR decidieron usar advisory locks de PostgreSQL de forma independiente, y cada uno asumió que su clave era única. **Dos usos que colisionen en la misma clave no producen ningún error**: producen un interbloqueo lógico que se manifiesta como lentitud o como un cuelgue aparentemente aleatorio, y que no aparece en pruebas secuenciales. El riesgo lo señalaron ADR-0005 §5.9 y su residuo 10.

Este registro es la **única fuente de verdad** del espacio de claves. Nadie debe tomar un advisory lock cuya clave no esté aquí.

## Reglas de uso

1. **Forma de dos enteros:** `pg_advisory_xact_lock(classid, objid)`. `classid` identifica el subsistema y sale de la tabla de abajo; `objid` distingue instancias dentro de ese subsistema (por ejemplo, un `user_id`).
2. **Siempre transaccional** (`pg_advisory_xact_lock`), nunca de sesión, salvo justificación escrita en el ADR correspondiente. El lock transaccional se libera solo al commit, al rollback y **al morir el proceso**; el de sesión puede dejar la cola atascada tras un `kill -9`.
3. **Nunca se sostiene durante E/S**: ni red, ni disco, ni llamadas a proveedores externos. La sección crítica es de milisegundos.
4. **`lock_timeout` obligatorio.** Valor de arranque propuesto: 5 s (ADR-0005 §5.9). Agotarlo es un fallo observable, no una espera indefinida.
5. **Orden de adquisición:** si una transacción necesita dos advisory locks, se toman en orden ascendente de `(classid, objid)`. Es la regla que evita interbloqueos entre subsistemas.
6. Toda entrada nueva **cita el ADR y la sección** que la justifica.

## Espacio de claves

> Los valores de `classid` son una asignación **propuesta**, confirmable durante la implementación. Lo vinculante es que sean **distintos entre sí** y que estén registrados aquí.

| `classid` | Subsistema | `objid` | Origen | Propósito |
|---|---|---|---|---|
| 1 | Migraciones de esquema | 0 (global) | ADR-0004 §7 | Un solo proceso aplica migraciones al arrancar |
| 2 | Exclusión de procesos `api` | 0 (global) | ADR-0006 §7 | Que N procesos `api` no compitan en tareas de arranque |
| 3 | Scheduler periódico | 0 (global) | ADR-0003 §55, ADR-0010 | Exclusión del componente periódico dentro de `melora-worker` |
| 4 | Scheduler de adquisición | 0 (global) | ADR-0005 §5.9, ADR-0028 §2.3 | Serializa la decisión de a quién se sirve y el movimiento de relojes virtuales. **Desde M15** la toma sólo `public.melora_claim_jobs` (`SECURITY DEFINER`, la ejecuta `melora_worker`), en una transacción corta que hace selección, cobro, intento, ritmo y lectura del freno; se retiene milisegundos y **nunca junto con la 5**. El `FOR UPDATE` de la fila de `acquisition_scheduler` que viene detrás también serializa una reclamación contra otra; la clave se conserva por este registro y por el contrato «nunca 4 y 5» (revisión final de M15). Orden con filas en §«Orden total con filas (M15)» |
| 5 | Estado por usuario: cuota y rangos | `user_id` (ver §«Cómo se deriva») | ADR-0005 §5.10, §16.6, ADR-0028 §2.5 | Hace atómico el *contar-comparar-insertar* de la cuota de solicitudes activas **y** el recálculo de `effective_rank` cuando cambian los bulks solapados de ese usuario (D-82). **Desde M15** cubre también la pausa y reanudación propias y la rotación de un lote (D-227, D-229); nunca junto con la 4 |
| 6 | Instalador de yt-dlp | 0 (global) | ADR-0010 §4.2 punto 3 | Que solo una réplica del worker instale la versión nueva. **Lock de sesión** (excepción justificada a la regla 2): la pasada dura minutos y no puede sostener una transacción; `pg_try_advisory_lock`, no bloqueante, y PostgreSQL lo libera si la conexión muere |
| 7 | Altas de playlist por usuario | `user_id`, derivado igual que la clave 5 | m9-playlists §2.1 | Serializa *contar-comparar-insertar* del tope de playlists vivas de un usuario. `lock_timeout` 5000 ms; al vencer, `DatabaseUnavailableError` (503 en la ruta) |
| 8 | Consumidor de `musicbrainz_lookup` | 0 (global) | ADR-0025 §4 | Que sólo una réplica del worker consulte MusicBrainz (límite de ~1 petición/s por IP). **Lock de transacción** `pg_try_advisory_xact_lock`, no bloqueante: si otra réplica lo tiene, el turno se salta; se mantiene durante la petición HTTP (≤10 s) y las escrituras |
| 9 | Drenador de lotes | 0 (global) | m14-download-all §3.4 | Que sólo un proceso `api` drene lotes por turno. **Lock de sesión** `pg_try_advisory_lock` (no `xact`), no bloqueante, en una conexión dedicada `AUTOCOMMIT` y **sostenido todo el turno**, llamadas al proveedor incluidas (con plazo duro por llamada). Excepción a la regla 2, igual que la 6: una transacción de minutos retendría `AccessShareLock` sobre muchas tablas (un `ALTER` de migración se encolaría detrás y todo lo demás detrás del `ALTER`) y dejaría la conexión *idle in transaction*. **Regla de seguridad obligatoria:** se suelta con `pg_advisory_unlock` en un `finally` y, si soltarla falla, se llama a `connection.invalidate()` para que la conexión no vuelva al pool con la 9 puesta (si no, ningún drenador de ningún proceso volvería a correr). Implementada en `data/advisory_lock.py::try_hold_bulk_drainer_lock`. Las escrituras por item van en transacciones aparte con la 5; la 9 nunca se pide desde una transacción que tenga la 5 |
| 10 | Versión de descargas | 0 (global) | ADR-0027 §2, m19-realtime §1.1 | Serializa en el orden de commit las subidas del contador `user_download_version`, para que la versión visible sea monótona. La toma el ayudante SQL `public.melora_bump_download_version` (desde disparadores diferidos; la pide siempre, sin memo, porque un ajuste local lo puede fijar cualquier rol; volver a pedirla en la misma transacción es gratis), **después** de comprobar que existe la fila del usuario: el borrado de un usuario no la toma. `lock_timeout` **5 s** fijado en el propio ayudante. Si se agota, aborta la transacción del escritor, que lo trata como fallo transitorio de base de datos (API `503`; worker y drenador, por su reintento). Invariante: ninguna transacción con `app_user ... FOR UPDATE` escribe tablas de descargas de otro usuario |
| 11 | Importación de álbumes por usuario | `user_id`, derivado igual que la clave 5 | saved-album-import §2 paso 6 [A6] | Serializa *contar-comparar-importar* del tope diario de álbumes copiados al catálogo (`catalog.album_import.created` en `audit_event`). La toma `library/external_album_save.py::import_and_save` antes de contar; nunca junto con otra clave. Al vencer `lock_timeout`, `DatabaseUnavailableError` (503 en la ruta) |
| 12 | Runner de importación de playlists | 0 (global) | m20-spotify-import [DM-3] | Que sólo un proceso `api` lea y resuelva importaciones de Spotify por turno. **Lock de sesión** `pg_try_advisory_lock`, no bloqueante, en conexión dedicada `AUTOCOMMIT` y sostenido todo el turno, llamadas al proveedor incluidas: misma excepción a la regla 2 y misma regla de invalidar la conexión si soltarla falla que la 9. Implementada en `data/advisory_lock.py::try_hold_playlist_import_runner_lock`. Las escrituras por expediente van en transacciones aparte con la 5 del dueño; la 12 nunca se pide desde una transacción que tenga la 5 |
| 13 | Runner de la sincronización de loved de Last.fm | 0 (global) | m22b DM-8 / `m22b-s7-runner.md` §1 y §2.3 | Que sólo un proceso `api` ejecute por turno la sincronización de loved (fase A y fase B). **Lock de sesión** `pg_try_advisory_lock`, no bloqueante, en conexión dedicada `AUTOCOMMIT` y sostenido todo el turno, llamadas al proveedor incluidas: misma excepción a la regla 2 y misma regla de invalidar la conexión si soltarla falla que la 9 y la 12. Implementada en `data/advisory_lock.py::try_hold_loved_sync_runner_lock`. Las escrituras van en transacciones aparte, sin la 5; la 13 nunca se pide desde una transacción que tenga la 5 |
| 14 | Radios `on_demand` por usuario | `user_id`, derivado igual que la clave 5 | m23c R-sA3 | Serializa *contar-desalojar-insertar* del tope de 10 radios `on_demand` en `personalization/radio_request.py::request_radio`, que la toma antes de leer el vínculo y de insertar. No depende de que exista fila en `mix_generation_state`. `lock_timeout` 5000 ms; al vencer, `DatabaseUnavailableError` (503). Orden: la 14, luego `lastfm_link FOR SHARE`, luego `mix`; nunca junto con la 5 ni la 7 |
| 15 | Pasada de copia de seguridad | 0 (global) | ADR-0044 decisión 1 (M25 P7) | Que sólo un proceso `api` haga una copia de seguridad por turno, ya sea la **nocturna** programada o un «Back up now» del administrador. **Lock de sesión** `pg_try_advisory_lock`, no bloqueante, en conexión dedicada `AUTOCOMMIT` y sostenido toda la pasada: misma excepción a la regla 2 y misma regla de invalidar la conexión si soltarla falla que la 9, la 12 y la 13. La pasada sostiene E/S de disco de principio a fin, así que no puede ser una transacción (medido: el volcado tarda ~1 s, pero los ficheros son **957,6 MB en 3,10 s** sobre el volumen gestionado por Docker, y un *bind* a un disco externo es otra medida que sigue sin hacer). **La programa y la ejecuta `api`, no el *scheduler* del worker (clave 3)**, porque el worker no monta `artwork` y monta `instance` en sólo lectura. Si otra réplica la tiene, el turno se salta. **Que «Back up now» use esta misma clave es decisión del orquestador, no del ADR** (`m25-p7-plan.md` §2.1): son la misma pasada, y dos simultáneas competirían por el diario —que tiene un solo escritor—, por el destino y por el disco. De ahí una obligación: el botón **necesita respuesta definida cuando la clave está ocupada** («ya hay una copia en curso»), no colgarse ni fingir que ha empezado. La 15 nunca se pide desde una transacción que tenga otra clave |
| 16 | Escritura de personalización por usuario | `user_id`, derivado igual que la clave 5 | plan del grafo de ListenBrainz, S3e | Serializa, por usuario, toda transacción que escribe con más de una sentencia (o tras otro cerrojo) en `personalization_readiness`, `mix*`, `mix_generation_state` o `recommendation_*`, frente al borrado de la cuenta y frente a las purgas. Se toma como **primera sentencia** de la transacción y, en el borrado, **antes** de `app_user FOR UPDATE`. Bajo la 16 el orden entre esas tablas deja de importar. Implementada en `data/advisory_lock.py::acquire_personalization_user_lock`. `lock_timeout` 5000 ms **restaurado** al terminar la espera (no queda puesto el resto de la transacción); al vencer, `PersonalizationLockTimeoutError` (503 en el api; en el worker, «no publicado» y reintento en el turno siguiente) |
| 17 | Puerta de instancia de personalización | 0 (global) | plan del grafo de ListenBrainz, S3e | `pg_advisory_xact_lock_shared` la toma quien escribe de un usuario, justo **antes** de la 16; la purga de instancia la toma **exclusiva** antes de `LOCK TABLE lastfm_link`. Así la purga no depende de tomar N claves 16. Implementada en `data/advisory_lock.py::acquire_personalization_instance_gate`. Mismo `lock_timeout` y mismo error que la 16 |

Orden de adquisición con la 16 y la 17 (junto con la 14 y las filas): `14 (sólo radio) → 17 (compartida; exclusiva en la purga de instancia) → 16 (usuario) → app_user (FOR UPDATE en el borrado, FOR SHARE en la radio, lectura simple en el worker) → lastfm_link → tablas de personalización del usuario, sin orden entre sí`.

## Orden total con filas (M15, ADR-0028 §2.5 y §3.3; 2026-10-22)

La regla 5 (claves en orden ascendente) no basta cuando las transacciones también bloquean **filas**:
M15 encontró un ciclo entre la reclamación (clave 10 por el disparador de 0034 y luego la fila uss) y
la pausa (la fila uss y luego la clave 10). El orden total, claves y filas juntas, es:

```
clave 4 → fila acquisition_scheduler → filas job_requester → filas user_scheduler_state
        → fila acquisition_job → fila job_attempt → clave 10 (al confirmar)
```

Dentro de un mismo tipo de fila, por clave: `user_id` para `user_scheduler_state` y para las
solicitudes de un job; `job_id` para las solicitudes de un usuario. **La clave 10 se toma siempre al
confirmar**, desde disparadores diferidos (0033/0034 y el de `paused_at` de 0035), así que queda la
última en cualquier transacción.

**El orden obliga a quien espera.** Un bloqueo con `NOWAIT` o `SKIP LOCKED` no espera nunca y no puede
cerrar un ciclo aunque se tome fuera de orden: es el caso del anclaje de la reclamación (§3.3 del ADR),
que bloquea filas `user_scheduler_state` con `FOR UPDATE SKIP LOCKED` antes de las solicitudes.

| Transacción | Lo que debe tomar, en orden |
|---|---|
| reclamación (`melora_claim_jobs`) | clave 4 → planificador → anclaje: uss (`FOR UPDATE SKIP LOCKED`) → solicitudes del job (`FOR SHARE NOWAIT`) → uss (`FOR UPDATE NOWAIT`) → job (`NOWAIT`) → `job_attempt` (nueva) → clave 10 al confirmar |
| informe y cierre (`melora_scheduler_report`) | planificador → job → `job_attempt` → clave 10 al confirmar |
| latido (`melora_renew_lease`) | job → `job_attempt` (lectura) |
| pausa y reanudación | clave 5 → **sus** solicitudes (`ORDER BY job_id FOR UPDATE`) → **su** fila uss (`paused_at`) → clave 10 al confirmar |
| rotación | clave 5 → items del lote → solicitudes (`eff_*`) → lote (`revision`) → clave 10 al confirmar |
| admisión y cancelación (`melora-api`) | clave 5 → solicitudes → job → clave 10 al confirmar |

**Ninguna transacción toma las claves 4 y 5 a la vez.** La reclamación sólo **espera** en tres sitios
—la clave 4, la fila del planificador y la clave 10 al confirmar— y ningún poseedor de esos puede estar
esperando algo que ella tenga. Agotar `lock_timeout` (`55P03`) o un `40P01` en la reclamación el worker
lo trata como «vacío, reintentar tras el sondeo» (ADR-0028 §2.5, R-M4).

## Cómo se deriva el `objid` de la clave 5 (M13, 2026-10-10)

La tabla dice «`objid` = `user_id`» y eso es la intención, pero no se puede
tomar literalmente: `pg_advisory_xact_lock(classid, objid)` recibe dos `int4`
con signo y un UUID son 128 bits. Hay que derivarlo, así que queda fijado aquí
en vez de en el código, que es el sentido de este registro.

**`objid = crc32(user_id.bytes)`**, reinterpretado como `int4` con signo: si el
valor sin signo es `>= 2**31`, se le resta `2**32`.

- **CRC32 y no `hash()`**: `hash()` de Python depende de `PYTHONHASHSEED`, así
  que dos procesos del mismo despliegue derivarían claves distintas para el
  mismo usuario y el lock **no serializaría nada**, en silencio. Es el tipo de
  fallo que no da error: la cuota volvería a ser aproximada y todas las pruebas
  seguirían verdes.
- **Las colisiones son aceptables y conviene decir por qué.** CRC32 no es
  criptográfico, así que dos `user_id` distintos pueden caer en el mismo
  `objid`. Eso serializa entre sí a dos usuarios sin relación: es un coste de
  rendimiento, nunca de corrección, porque cada petición sigue contando y
  comparando **su propia** cuota dentro de la sección crítica.
- El `lock_timeout` de esta clave es **5000 ms**, por la regla 4 de abajo.
  Agotarlo sale como un fallo explícito de base de datos, no como una admisión
  que se cuela.

La derivación del `objid` vive en `melora/acquisition/store.py`
(`_active_request_quota_lock_objid`); el advisory lock en sí se toma con el
envoltorio público con nombre `acquire_active_request_quota_lock` de
`melora/data/advisory_lock.py` -- mismo patrón que `acquire_migrations_lock`
y `acquire_owner_bootstrap_lock` para las claves 1 y 2. Antes `store.py`
llamaba directamente a la mecánica privada de ese módulo, que era una
excepción al patrón y se corrigió en el segundo lote de arreglos de revisión
de M13.

## Qué queda abierto

1. **Confirmar los valores de `classid`** durante la primera implementación, o sustituirlos por constantes con nombre en un único módulo compartido.
2. Decidir si `objid` para las entradas globales es `0` o el identificador de la instancia, en caso de que alguna vez convivan varias bases de datos lógicas.
3. **Alcance ampliado el 2026-09-12 (D-82):** la clave 5 pasó de cubrir solo la cuota a cubrir también el recálculo de rangos derivados. Cualquier ampliación futura del alcance de una clave se anota aquí, porque cambia qué transacciones compiten entre sí.
4. Añadir una prueba que falle la build si alguien toma un advisory lock con una clave que no esté en este registro.
