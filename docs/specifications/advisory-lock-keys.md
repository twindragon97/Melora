# Registro central de claves de advisory lock

Fecha: 2026-09-12 · Estado: **vivo**. Este documento se actualiza cada vez que un módulo empieza a usar un advisory lock.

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
| 4 | Scheduler de adquisición | 0 (global) | ADR-0005 §5.9 | Serializa la decisión de a quién se sirve y el movimiento de relojes virtuales |
| 5 | Estado por usuario: cuota y rangos | `user_id` (ver §«Cómo se deriva») | ADR-0005 §5.10, §16.6 | Hace atómico el *contar-comparar-insertar* de la cuota de solicitudes activas **y** el recálculo de `effective_rank` cuando cambian los bulks solapados de ese usuario (D-82) |
| 6 | Instalador de yt-dlp | 0 (global) | ADR-0010 §4.2 punto 3 | Que solo una réplica del worker instale la versión nueva. **Lock de sesión** (excepción justificada a la regla 2): la pasada dura minutos y no puede sostener una transacción; `pg_try_advisory_lock`, no bloqueante, y PostgreSQL lo libera si la conexión muere |
| 7 | Altas de playlist por usuario | `user_id`, derivado igual que la clave 5 | m9-playlists §2.1 | Serializa *contar-comparar-insertar* del tope de playlists vivas de un usuario. `lock_timeout` 5000 ms; al vencer, `DatabaseUnavailableError` (503 en la ruta) |
| 8 | Consumidor de `musicbrainz_lookup` | 0 (global) | ADR-0025 §4 | Que sólo una réplica del worker consulte MusicBrainz (límite de ~1 petición/s por IP). **Lock de transacción** `pg_try_advisory_xact_lock`, no bloqueante: si otra réplica lo tiene, el turno se salta; se mantiene durante la petición HTTP (≤10 s) y las escrituras |
| 9 | Drenador de lotes | 0 (global) | m14-download-all §3.4 | Que sólo un proceso `api` drene lotes por turno. **Lock de sesión** `pg_try_advisory_lock` (no `xact`), no bloqueante, en una conexión dedicada `AUTOCOMMIT` y **sostenido todo el turno**, llamadas al proveedor incluidas (con plazo duro por llamada). Excepción a la regla 2, igual que la 6: una transacción de minutos retendría `AccessShareLock` sobre muchas tablas (un `ALTER` de migración se encolaría detrás y todo lo demás detrás del `ALTER`) y dejaría la conexión *idle in transaction*. **Regla de seguridad obligatoria:** se suelta con `pg_advisory_unlock` en un `finally` y, si soltarla falla, se llama a `connection.invalidate()` para que la conexión no vuelva al pool con la 9 puesta (si no, ningún drenador de ningún proceso volvería a correr). Implementada en `data/advisory_lock.py::try_hold_bulk_drainer_lock`. Las escrituras por item van en transacciones aparte con la 5; la 9 nunca se pide desde una transacción que tenga la 5 |
| 10 | Versión de descargas | 0 (global) | ADR-0027 §2, m19-realtime §1.1 | Serializa en el orden de commit las subidas del contador `user_download_version`, para que la versión visible sea monótona. La toma el ayudante SQL `public.melora_bump_download_version` (desde disparadores diferidos; la pide siempre, sin memo, porque un ajuste local lo puede fijar cualquier rol; volver a pedirla en la misma transacción es gratis), **después** de comprobar que existe la fila del usuario: el borrado de un usuario no la toma. `lock_timeout` **5 s** fijado en el propio ayudante. Si se agota, aborta la transacción del escritor, que lo trata como fallo transitorio de base de datos (API `503`; worker y drenador, por su reintento). Invariante: ninguna transacción con `app_user ... FOR UPDATE` escribe tablas de descargas de otro usuario |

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
