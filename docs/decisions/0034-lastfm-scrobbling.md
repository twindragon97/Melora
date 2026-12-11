# ADR-0034 — Scrobbling, Now Playing y Me gusta hacia Last.fm (M22)

- Estado: **Aceptada**, 2026-10-30 (D-295, D-296). Enmiendas de §9 aplicadas en los documentos afectados.
- **Enmendada el 2026-12-11 (D-459):** §2, §6 (una fila) y §7; ver «Enmienda 2026-12-11 (D-459)» al final. El texto aceptado no se reescribe; donde choque, manda la enmienda.
- Alcance: sólo arquitectura de M22 (A1-A7 de la guía §5.2). Contrato HTTP, textos, pantallas y pruebas van a la especificación.
- Fuentes vinculantes: D-293, D-294, D-167, D-67, D-290 en `docs/discovery/open-questions.md`; `docs/research/lastfm-official/mediciones-m22.md`, que manda sobre cualquier suposición. Detalle y citas: `docs/research/lastfm-official/guia-implementacion-m22.md`.
- Migración que implica: **0045** (0044 está aplicada e inmutable, D-291). Dependencias nuevas: ninguna.

**Marcas.** `[MEDIDO Mn]` mediciones-m22 · `[OFICIAL]` páginas de Last.fm, vía guía · `[OWNER D-n]` vinculante · `[PROPIA]` decisión de este ADR, revisable · `[INFERENCIA]` razonamiento nuestro, sin confirmar · `[REPO]` comprobado en el árbol.

## Contexto: lo medido que condiciona el diseño

1. **En un lote mixto la respuesta no viene en el orden enviado:** enviadas 3, 4 (filtrada), 5; devueltas 3, 5, 4, aceptadas primero `[MEDIDO M5]`. Lo que `0012:155` y `:152` daban por hecho no se puede hacer por posición.
2. Cada entrada devuelve un `timestamp` igual al enviado `[MEDIDO M2, M3, M4, M6]`. En M5 el guion comparó por posición, así que allí la igualdad no se observó entrada a entrada; se sostiene en que `accepted + ignored` suma lo enviado y en el orden de los nombres `[INFERENCIA]`. Con códigos 3, 4 y 5 no se ha observado. El diseño de §5 falla hacia `unconfirmed` si esto no se cumple.
3. Forma JSON: `scrobble` objeto con una pista y array con varias; `corrected` y `code` cadenas; `#text` ausente o vacío, también en una filtrada; `@attr.accepted` e `ignored` números `[MEDIDO M2, M3, M6]`.
4. Errores: HTTP 400 con cuerpo `{"message", "error"}`, `error` numérico, **sin `Retry-After`** ni cabecera de límites `[MEDIDO M1]`. Ninguna cifra de ritmo es oficial `[OFICIAL, ausente]`.
5. Firma correcta con `artist[10]`, mayúsculas y no-ASCII `[MEDIDO M3, M6]`.
6. `track.love` y `track.unlove`: 200 con `{}`, repetibles, también el unlove de lo nunca amado `[MEDIDO M9, M10, M11]`.
7. `track.updateNowPlaying`: 200, sin nada que el servidor necesite `[MEDIDO M8]`.

## Decisión

### 1. A1: acceso del worker a la `sk` y a `auth_error` (enmienda ADR-0033)

El worker envía scrobbles y loves, así que lee la `sk` y marca `auth_error`. **GRANT por columnas en la 0045**, cuyo comentario declara que deja de valer el de `0044:155-158` `[REPO]`.

| Objeto | Rol | Permiso |
|---|---|---|
| `lastfm_link` | worker | añade `SELECT (session_key_ciphertext, session_key_key_version, lastfm_username_key, linked_at)` y `UPDATE (status, status_changed_at)` |
| `scrobble_outbox`, `lastfm_love_queue` | worker | `SELECT, UPDATE, DELETE` |
| `scrobble_outbox`, `lastfm_love_queue` | app | `SELECT, INSERT, UPDATE, DELETE` |
| `lastfm_love_sent` | worker | `SELECT, INSERT, DELETE` |
| `lastfm_love_sent` | app | `SELECT, DELETE` |
| `lastfm_instance_state` | ambos | `SELECT, UPDATE` |

- El worker **no** recibe acceso a `listen`, `track_like` ni catálogo: los nombres y `duration_s` se copian al encolar (§4), y la duración sale de `listen.duration_ms`, no del catálogo.
- `downgrade` revoca los GRANT de columnas sobre `lastfm_link`, que no caen con ninguna tabla.
- Las tablas de usuario van en `USER_SCOPED_TABLES` y en el `TRUNCATE` de `test_owner_bootstrap.py`; estados y motivos como tuplas literales (`.claude/rules/server.md`).
- **Ninguna tabla nueva cuelga de `lastfm_link`:** FK a `app_user` con `CASCADE`, porque revincular borra esa fila (`link_store.py:81-83`) `[REPO]`.
- **El paso a `auth_error` lleva guarda:** `UPDATE ... WHERE user_id = :u AND status = 'linked' AND linked_at = :leido_al_reclamar`. Sin ella, el error 9 de un lote en vuelo marcaría el vínculo nuevo de un usuario que acaba de revincular `[PROPIA]`.

**Coste aceptado, sin maquillar:** hoy el worker tiene el llavero pero no puede leer los `ciphertext`; con este GRANT, un worker comprometido puede descifrar todas las `sk`. El inventario decía que no amplía su capacidad: la amplía. Es inherente a que el worker envíe.

**Alternativas.** (a) **Que `api` envíe y el worker no toque la `sk`:** mete un bucle de fondo en `api` o un canal entre procesos, y contradice `0012:140`. (b) **Función `SECURITY DEFINER`:** el mismo poder con más mecanismo y un solo llamador. (c) **`SELECT` de toda la tabla:** nada lo pide. (d) **Tabla aparte de credenciales:** rediseña M21 sin ganar aislamiento.

### 2. A2: puerta única, disyuntor y parada

**Entra en M22 lo mínimo que cumple el invariante «una sola puerta» de `0012:91`. No entran el reparto 20/80, el AIMD ni las clases P3-P5** `[PROPIA]`: M22 no tiene tráfico de fondo que compita (ver pregunta Q1, porque D-67 los pide). El límite que se añade es **presupuesto interno de Melora, no un límite de Last.fm** `[OFICIAL, ausente]`.

**Estado en PostgreSQL**, tabla de una fila `lastfm_instance_state`: `stopped_at`, `stop_reason`, `rate_limited_until`, `consecutive_rate_limits`. Así un reinicio no olvida una suspensión y `api` y worker ven lo mismo. Se lee antes de cada llamada y se escribe sólo ante 26, 29, 10 y 13: nada de una escritura por petición. El **ritmo** es local del proceso, sin estado compartido.

Toda llamada, auth de M21 incluida, pasa por una puerta (`lastfm/gate.py` `[nombre orientativo]`); una prueba de arquitectura comprueba que sólo `providers/lastfm_client.py` conoce el host (`0012:91`).

| Señal | Reacción | Base |
|---|---|---|
| **26** | Parada total persistente: ninguna petición, tampoco auth. Se levanta sólo con una orden de `entrypoints/cli.py`: no hay UI hasta M24b, y el reinicio no la borra | No reintentar `[OFICIAL]`; parada `0012:310`; orden `[PROPIA]` |
| **10**, o **13 con sonda en 13** | Parada igual, pero el arranque la limpia: el único arreglo es cambiar el entorno y reiniciar. Si sigue mal, la primera llamada la repone | `[PROPIA]` |
| **29** | Disyuntor global, por IP `[OFICIAL]`. `rate_limited_until = now + backoff` exponencial con *jitter*: 60 s, doble en cada 29, tope 1 h, configurables `[PROPIA]`. Al vencer, **una** sonda del worker con `auth.getToken`: bien, se cierra y el contador vuelve a 0; 29, sigue | D-67; sin `Retry-After` `[MEDIDO M1]`, no se lee esa cabecera |

**Con el 29 abierto** (lectura propia de «preservar las interactivas cuando sea posible», D-67):
- scrobbles y loves esperan en su cola, sin consumir intentos: no se pierde nada;
- **Now Playing se descarta:** es lo único que no se reintenta `[OWNER D-293.2]` y seguir mandando con un 29 recibido arriesga el 26 `[INFERENCIA]`;
- **auth pasa** (P0, `0012:288`): hay un usuario esperando y su volumen está acotado por `0033:201`;
- un 29 recibido por `api` también abre el disyuntor.

**Ritmo.** En el worker, una petición cada vez y un intervalo mínimo configurable, por defecto 1 s `[PROPIA, presupuesto interno]`. **Equidad:** un lote por turno y usuario, con cursor sobre `user_id`, sin tabla `[PROPIA]`. **Now Playing sale de `api`** porque D-293.2 prohíbe la cola y el turno del worker son 5 s (`lastfm_link_poll.py:31`, vía guía): la ruta lee vínculo, visibilidad y nombres sin red, entrega a un conjunto de hilos acotado y responde. Si está lleno o la puerta está cerrada, se descarta. Intervalo por usuario de 2 s en memoria de `api`, descartando lo que se pase `[PROPIA]`: un salto rápido puede dejar en el perfil la pista anterior hasta la siguiente; se acepta. No persiste nada ni registra el nombre de la pista.

**Consecuencia aceptada:** el ritmo no se coordina entre procesos. `api` y worker pueden coincidir, en volúmenes pequeños `[INFERENCIA]`.

**Alternativas.** (a) **Gestor completo de `0012` §7:** tres clases con tráfico real no justifican reparto por bolsas, y las cifras no se pueden calibrar. (b) **Estado en memoria:** un reinicio borra el 26 y los procesos no lo comparten. (c) **Now Playing por el worker con cola corta:** prohibido por D-293.2. (d) **Parar todo con el 29, auth incluida:** D-67 pide lo contrario cuando sea posible.

### 3. A3: outbox, lápidas y purga

`scrobble_outbox`: `id`, `user_id` (FK `app_user` `CASCADE`), **`listen_id` con `UNIQUE`**, `artist`, `track`, `album?`, `duration_s?`, `timestamp_utc`, `state`, `attempts`, `next_attempt_at`, `claimed_at?`, `ignored_code?`, `drop_reason?`, `resolved_at?`, `created_at`. Estados de `0012:152`; motivos `rejected`, `expired`, `retries_exhausted`, `unconfirmed_expired`, `account_changed`.

- **Clave:** la idempotencia de ingesta ya existe, `UNIQUE (user_id, client_listen_id)`, y sólo se encola con `recorded` (`listen_store.py:28-38`) `[REPO]`. `(user_id, identidad, timestamp)` de `0012:151` confundiría dos escuchas legítimas en el mismo segundo y una fusión de pistas podría reabrirla. **Sin FK a `listen`** `[PROPIA]`: `melora_app` no borra escuchas (`0022:67-69`) y el usuario cae por su propia cascada, de modo que la FK sólo añadiría un acoplamiento entre módulos.
- **Lápidas: se mantienen, pero cambia su motivo.** `0012:183` las justificaba para no reabrir la clave ante un reenvío tardío; con `listen_id` ese riesgo desaparece. Ahora sirven para contar «N descartados» hasta los 14 días `[OWNER D-293.6, D-294.7]` y para «Recently scrobbled». Al llegar a terminal se vacían `artist`, `track`, `album` y `duration_s`. Caen con ello los contadores previos a purgar de `0012:183` (D-293.16) y la validación `retención ≥ ventana` de `0012:178`.
- **Las 3 últimas `accepted` por usuario no se purgan** `[OWNER D-294.6]`: `ROW_NUMBER() OVER (PARTITION BY user_id ORDER BY timestamp_utc DESC, id DESC) > 3`, contando todas las `accepted` del usuario y borrando sólo las vencidas. La lectura llega a la pista con `listen_id → listen.track_id`, siguiendo `merged_into_id`, así que no necesita los nombres vaciados `[PROPIA]`.
- **Purga** por lotes e idempotente (`0012:191`); aplica también las transiciones por ventana.

**Alternativas.** (a) **Clave de `0012:151`:** arriba. (b) **Borrar la fila al entregar:** rompería D-294.6 y D-294.7. (c) **Conservar los nombres en lápidas:** más dato privado sin consumidor.

### 4. A4: frontera de módulos, quién encola

**Encolan las rutas** (`routes/listens.py`, `routes/library.py`), componiendo como `listen_visibility`, con funciones de `lastfm/`; `playback` y `library` no importan `lastfm` (`0022:64-66`) `[REPO]`. `0012:140` pasa a decir esto. La ingesta no hace red (`0012:169`).

- **Misma transacción** que la escritura de origen (`listens.py:150`) `[REPO]`.
- **Condiciones, evaluadas sólo al encolar:** hay fila de `lastfm_link`, también en `auth_error` `[INFERENCIA, de D-293.7 y 0012:190]`; `started_at >= linked_at`; dentro de ventana `[OWNER D-293.6, D-293.7]`. Nunca se revalida `linked_at` al enviar: revincular lo adelanta y anularía lo que D-293.7 manda entregar.
- **`SELECT ... FOR SHARE` del vínculo al encolar** `[PROPIA]`: serializa con desvincular y revincular, y evita una fila huérfana que se entregaría a un vínculo futuro.
- Nombres según D-293.15; `albumArtist` no se envía `[OWNER D-294.2]`; `chosenByUser` tampoco `[OWNER D-293.10]`.
- `put_like` y `delete_like` deben decir **si cambió de verdad** (`like_store.py:80-110` hoy no lo dicen) `[REPO]`, para enganchar en `library.py:494,:517` sólo entonces.

**Alternativas.** (a) **Encolar en `playback`/`library`:** rompe `0022:64-66`. (b) **Disparador de base de datos:** lógica de producto invisible para el código. (c) **Que el worker derive el outbox leyendo `listen`:** obliga a darle ese permiso, y lo decidido al escuchar se decidiría después.

### 5. Envío por lotes y correspondencia por `timestamp`

Dos transacciones sin nada abierto durante la llamada (guía §3.4): reclamar con `FOR UPDATE SKIP LOCKED`, comprobando que el vínculo sigue `linked` y descartando lo fuera de ventana; llamar; aplicar. Orden `timestamp_utc, id`, por usuario. El *should* de Last.fm sobre orden es recomendación `[OFICIAL]`; la decisión de mantenerlo es propia. Un usuario sólo tiene turno si su fila **más antigua** tiene `next_attempt_at <= now`: con eso las pausas no dejan colarse a lo nuevo.

**Hecho medido que manda:** la respuesta no viene en orden `[MEDIDO M5]`. Por tanto:

1. **Cada lote lleva `timestamp` únicos** y **las filas se casan por `timestamp`**, comparando la cadena enviada. No por posición, ni por nombre (`corrected`).
2. **Dos escuchas del mismo usuario en el mismo segundo van a lotes distintos** `[PROPIA]`: el lote se cierra en la primera colisión, lo que conserva el orden, y la segunda sale en el turno siguiente. No se altera el `timestamp` (`[OFICIAL]`: es cuándo empezó) ni se descarta ninguna (D-293.9). Si Last.fm deduplicara ese caso, es desconocido y no se asume.
3. **Una fila sin exactamente una entrada que le case, o una entrada sobrante, lleva a `unconfirmed`, sin reenvío** `[OWNER D-293.3, aplicado]`: toda fila no casada queda `unconfirmed`, y la entrada sobrante, que no tiene fila, se registra sólo como recuento.
4. **`@attr` incoherente** (la suma no da lo enviado, o no coincide con los `code`): el lote entero `unconfirmed` `[PROPIA]`. No hay atajo «`ignored = 0`, todas `accepted`»: un solo camino, para lotes de 1 y de 50.

Con eso existe la correspondencia que pide D-294.5, y aplica su **rama «con correspondencia»**.

**Reacción por fila casada, decide el `code`** (`#text` llega vacío, `[MEDIDO M2]`):

| `code` | Fila |
|---|---|
| `0` | `accepted`, nombres vaciados |
| `1`-`4` o desconocido | `ignored(code)`, terminal, un registro con el código y **nunca** el nombre `[OWNER D-293.16]`; no entra en «N descartados» |
| `5` | `pending`, sin intento; `next_attempt_at` de **todas** las `pending` del usuario pasa al siguiente 00:00 UTC `[OWNER D-294.5]`. Sin tabla de pausas. «Día» no está definido `[OFICIAL, ausente]` |
| Ausente o no numérico | `unconfirmed` |

Un cuerpo `ok` que el parser no entiende, incluida una excepción del parser: `unconfirmed`, nunca reintento (error 1 de la guía §1).

**Recuperación de `sending`** `[PROPIA, aplicación de D-293.3]`: lo reclamado hace más de 120 s pasa a `unconfirmed`, comprobado en cada turno y no sólo al arrancar. Cubre también haber recibido respuesta y no poder escribirla. **Sólo el `POST` manual pasa de `unconfirmed` a `pending`** `[OWNER D-293.3]`, y dentro de ventana; después, `unconfirmed_expired` (`0012:185`).

### 6. A5: mapa de errores y `_call` con `sk`

`_call(method, extra, *, sk=None, timeout=...)`. Toda salida de error lleva **categoría** y **entrega**:

| Entrega | Cuándo |
|---|---|
| `NOT_SENT` | `httpx.ConnectError` (DNS y TLS incluidos), `ConnectTimeout`, `PoolTimeout` |
| `REJECTED` | Respuesta con código de error legible, o HTTP 400 |
| `MAYBE_DELIVERED` | **Por defecto, y todo lo demás:** `WriteTimeout`, `WriteError`, `ReadTimeout`, `ReadError`, `RemoteProtocolError`, plazo o tamaño agotados en `_read_within_deadline`, 3xx, 5xx sin código legible, 200 ilegible |

Hoy `lastfm_client.py:142-144` y `:154,:159-160` lo aplastan todo en `UNAVAILABLE`, y sin esta distinción no se puede cumplir D-293.3 `[REPO]`. Que `ConnectError` envuelva los fallos de TLS es conocimiento de la biblioteca sin comprobar aquí: lo fija una prueba en la pieza. Una clase no prevista es `MAYBE_DELIVERED`: un error aquí pierde, no duplica.

**El mapa recibe el método** (`_error_from_code` hoy no; `:173-181`) y mantiene el comportamiento de M21 en `auth.*`. Reacción con `sk`, y lo no listado según guía §2.3:

| Señal | `track.scrobble` | `track.love`, `track.unlove` | Now Playing |
|---|---|---|---|
| `NOT_SENT` | `pending`, **sin** intento `[PROPIA]`, *backoff* | igual | descarta |
| `MAYBE_DELIVERED` | **`unconfirmed`** `[OWNER D-293.3]` | reintento con intento `[MEDIDO M9: repetible]` | descarta |
| 8 | **`unconfirmed`** `[OWNER D-294.4]` | reintento `[OWNER D-294.4]` | descarta |
| 11, 16 | `pending`, intento +1, *backoff* `[OFICIAL]`; a los 10, `retries_exhausted` `[OWNER D-293.6]` | igual | descarta |
| 9 | `pending`, sin intento; `auth_error` de ese usuario, `account.link_changed` | igual | descarta |
| 4 | `pending`, sin intento; pausa de ese usuario con *backoff*; registro de error; **sin** `auth_error` hasta M14 | igual | descarta |
| 29, 26, 10 | `pending`, sin intento; §2 | igual | sólo 26 y 29 actúan sobre la puerta |
| 13 | Sonda `auth.getToken`: bien, lote `dropped(rejected)` y alerta; 13, parada y `pending` | igual; el rechazado se borra de la cola | descarta |
| 2, 3, 5, 6, 7, 15, 27, otro entero, HTTP 400 | `dropped(rejected)` | se borra de la cola, registro | descarta |
| `error` no entero | `unconfirmed` | reintento | descarta |

- **Diferencia con la guía** `[PROPIA]`: `NOT_SENT` no consume intentos. No se ha enviado nada, y distinguir TLS de otra conexión sería frágil. Una caída de red larga queda acotada sólo por la ventana de 14 días `[OWNER]`.
- **Plazos** `[PROPIA]`: los 3 s por fase y 8 s de `:35,:40` son para auth. Con D-293.3, un plazo corto convierte una respuesta lenta en `unconfirmed`, así que las escrituras del worker usan lectura 15 s y total 30 s. No hay transacción abierta durante la llamada. Now Playing se queda en los actuales.
- **`User-Agent`** identificable `[OFICIAL]`, deuda de M21 (`:79-80`) `[REPO]`.
- **Registro:** código y `message` truncado a 200 caracteres, y sustituido si contiene cualquier valor enviado `[PROPIA]`: M1 midió que no repite parámetros en **dos** casos, y no basta. Nunca `sk`, `api_sig`, cuerpo ni nombres.
- `0012:136` se mantiene: 9 no borra el vínculo. La alerta al admin es hoy un registro de error; el estado en Administración llega con M24b.

**M14 medido el 2026-10-30: da 9 (`mediciones-m22.md`), así que «Error 9 ⇒ `auth_error`» es `[MEDIDO]` y nada cambia.** Lo que se razonaba antes de medir: **«Error 9 ⇒ `auth_error`» era `[INFERENCIA]`:** que revocar invalide la `sk` y que 9 pida reautenticar son oficiales; que lo uno produzca lo otro, no. Salidas:

| M14 da | Qué cambia |
|---|---|
| 9 | Nada; la marca pasa a `[MEDIDO]` |
| 4 | El 4 con `sk` pasa a `SESSION_REVOKED`, como el 9; desaparece la pausa sin marcar. El GRANT no cambia |
| `ok` u otro | La revocación no se detecta así: se documenta, ningún código marca `auth_error`, y se pregunta al owner qué hacer con los envíos de una cuenta revocada |

### 7. A6: qué identifica un love para retirarlo

**Tabla `lastfm_love_sent`**, PK `(user_id, track_id)`, con `artist` y `track` tal como se enviaron y `sent_at`. **Regla: sólo se envía `unlove` si hay fila.** Con eso D-294.1 sale solo: un like anterior a vincular no tiene fila, y un unlike suyo no hace nada `[OWNER D-293.4, D-294.1]`. El unlove usa los nombres de la tabla, no los actuales, porque el love se direcciona por nombre `[OFICIAL]`.

- **La fila se escribe al reclamar el love, no al recibir el 200** `[PROPIA]`: significa «pudo haberse amado». Si un love agota el plazo y el usuario quita el like mientras tanto, escribir al 200 no dejaría fila, el unlove no saldría y quedaría un corazón. Un unlove de más es inocuo `[MEDIDO M10]`. Se borra con un rechazo definitivo del love y al confirmar el unlove.
- **`lastfm_love_queue`**, PK `(user_id, track_id)`: `action`, nombres, `state`, `attempts`, `next_attempt_at` y un `version`. Like y unlike seguidos se reducen a lo último (`0012:203`). El turno reclama una versión y sólo borra la fila si sigue siendo esa, así que un cambio durante la llamada queda pendiente. Máquina completa en la especificación.
- Sin vínculo no se encola; en `auth_error` sí. Mismos topes que scrobble, con la ventana contada desde `created_at` `[PROPIA]`. **Desvincular y revincular con otra cuenta borran cola y tabla** `[PROPIA, extensión de D-293.7]`: tras desvincular, un like anterior vuelve a ser «anterior a vincular», lo que deja un corazón de más y nunca borra uno ajeno. Revincular con la misma cuenta las conserva.
- FK a `track` con `CASCADE`: si la pista desaparece, se olvida. Una fusión deja la fila en la pista absorbida y el unlike de la superviviente no envía nada: el fallo es un corazón de más, no un borrado `[PROPIA]`.

**Alternativas.** (a) **`liked_at >= linked_at`:** `delete_like` no devuelve la fecha (`like_store.py:106-110`) `[REPO]`, revincular mueve `linked_at` y dejaría sin retirar lo ya llevado, no da los nombres enviados y no sirve a M22b (`0012:235-239`). (b) **Enviar siempre el unlove:** prohibido por D-294.1. (c) **Reutilizar el outbox:** `0012:203` lo separa, y un love no tiene `timestamp`.

### 8. A7: JSON, cerrado

`format=json` en escritura. **M2 y M7 mostraron la misma información** `[MEDIDO]`; es lo que ya usa el cliente (`:134`) `[REPO]`, y XML añadiría un segundo parser. Que el JSON de estos métodos no tenga ejemplo oficial `[OFICIAL, ausente]` lo cubre el parser, que falla hacia `unconfirmed`.

Parser **desde la forma medida, con *fixtures* reales**: `scrobbles.scrobble` objeto o array; `@attr.accepted` e `ignored`; `corrected` y `code` cadenas; `#text` opcional o vacío; **decide el `code`**, y uno desconocido es ignorada sin romper (§5). Se leen también los no 200, porque un error real llega con 400 y cuerpo `[MEDIDO M1]`. Love y unlove: éxito es 200 sin clave `error`; no se analiza nada más. Las correcciones se ignoran `[OWNER D-293.15]`.

**Para M22b, sin decisión aquí:** `user.getLovedTracks` no reflejó un love justo después de escribirlo `[MEDIDO M9, un solo caso; retraso de propagación es INFERENCIA]`. No se comprueba un love leyendo la lista, ni su ausencia significa unlove. Si un love repetido cambia la fecha sigue sin medir.

### Revincular y desvincular (D-293.7, D-293.11)

Revincular sólo llega con una fila en `auth_error` o sin fila (`link_store.py:72,:81-83`) `[REPO]`; sin fila ya no hay nada que comparar, porque desvincular lo borró todo. En `link_store`, en la misma transacción y antes del `DELETE`, por los dos caminos:

- **Misma `lastfm_username_key`:** lo pendiente sigue y se entrega `[OWNER D-293.7]`.
- **Otra cuenta:** `pending`, `sending` y **también `unconfirmed`** pasan a `dropped(account_changed)` `[PROPIA]`: un reintento manual posterior entregaría escuchas de A en el perfil de B (error 3 de la guía §1). Las `accepted` e `ignored` de la cuenta anterior se borran `[PROPIA]`, para que «Recently scrobbled» no enseñe lo entregado a otro perfil. Ver Q2.
- **Desvincular:** en la transacción de `unlink`, se borran las filas del usuario en cualquier estado, con el recuento para la hoja leído antes `[OWNER D-293.11]`. Sin envío final. Un lote en vuelo actualiza 0 filas y no reinserta nada (`0012:403`).

## 9. Enmiendas que aplica la aceptación (aplicadas el 2026-10-30)

Líneas comprobadas por mí salvo las marcadas †, que vienen de la guía §6 sin releerlas.

### ADR-0012 (`docs/decisions/0012-lastfm-integration.md`)

| Línea | Cambia a |
|---|---|
| :71 | POST de escritura por HTTPS: medido, M1 |
| :93 | `format=json`: cerrado, §8 |
| :136 | Error 9 ⇒ `auth_error`: inferencia hasta M14, §6 |
| :140 | Encolan las rutas, no el módulo de Playback, §4 |
| :142-146 | Tiempo acumulado: lectura de Melora; «played» no se define |
| :150 | Columnas de §3 (`listen_id`, sin identidad canónica ni `album_artist`) |
| :151 | Clave `UNIQUE (listen_id)` |
| :153 | *Should*, y orden `timestamp_utc, id` |
| :155 | Estado por fila casada por `timestamp`, no por posición, §5 |
| :158, :507, :512 | Resueltos por D-293.3 y D-293.6 |
| :161, :185, :199 | En la tarjeta: «N sin confirmar», «N descartados» (D-293.5) |
| :163 | 1-4: sólo registros (D-293.16). 5: D-294.5. Código desconocido, ignorada |
| :178 | Sin validación `retención ≥ ventana` |
| :183 | Motivo de la lápida, y sin contadores previos, §3 |
| :188, :309 | El 8 en scrobble es `unconfirmed` (D-294.4); fuera «red después de conectar» |
| :190 | Revincular entrega sólo con la misma cuenta; `NOT_SENT` no consume intentos |
| :203 | Sin `autocorrect`; título visible y artista principal; tabla de §7 |
| :295, :299 | Equidad con cursor; AIMD y reparto aplazados, §2, sujeto a Q1 |
| :306-314 | Tabla de §6; el 4 depende del método; 13 con sonda; añadir 2, 3, 5, 6, 7, 27 |
| :308 | Con 29: auth pasa, Now Playing se descarta, love espera |
| :316 | Love no devuelve error al usuario: va a cola. Now Playing se descarta |
| :357 | Según D-294.8 (no toca M22) |
| :395 | Sin envío final (D-293.11) |

### ADR-0022 (`docs/decisions/0022-listening-events-and-private-session.md`)

| Línea | Cambia a |
|---|---|
| :46-51 | Se añade el aviso de inicio, sólo para Now Playing, con `track_id`: una vez por reproducción, sin reintentos ni cola, nunca en sesión privada (D-293.2). **No es un evento crudo y no se guarda;** la fila de escucha no cambia |
| :77-79 | «Nada de M22 lo necesita» sigue siendo cierto de los eventos crudos, pero hay que decir que Now Playing sí necesita conocer el inicio |

### ADR-0033 (`docs/decisions/0033-lastfm-link-architecture.md`)

| Línea | Cambia a |
|---|---|
| :23 | «Error 9 ⇒ `auth_error`»: inferencia hasta M14 |
| :129-130 | Los datos derivados ya existen: desvincular borra lo de §«Revincular y desvincular» |
| :134 | `auth_error` lo pone el worker, con el GRANT y la guarda de §1 |
| :203 | Qué entra del gestor, §2 |

**Sin enmienda aquí:** `:18,:22,:187,:193` (`cb`), que D-294.3 mantiene y `improvements.md` recoge. `MIG:0044:155-158` no se edita: lo dice la 0045.

### `docs/specifications/integrations/lastfm.md`

| Línea | Cambia a |
|---|---|
| :41 | Tabla ASCII en arrays; UTF-8 y vector oficial |
| :56, :398 | Las páginas mencionan HTTPS sólo para móvil; escritura medida, M1 |
| :64, :84, :95, :97†, :103, :106-108†, :113, :114 | En escritorio no redirige; sin *callback* es el camino normal (D-290) |
| :70 | *"infinite lifetime by default"* |
| :71 | Revocar da 9: inferencia hasta M14 |
| :73, :290 | Avisar sin borrar, como `0012:136` |
| :127 | `ignoredMessage`; forma JSON medida |
| :138-139 | *recommended*, *should* |
| :146-152 | Añadir el 0 y que puede haber nuevos |
| :160, :374 | Resuelto por D-293.3 |
| :184, :359 | Sin `autocorrect` en love; D-293.15 |
| :196 | Orden no documentado (M22b) |
| :267, :289, :572 | El 8: contradicción oficial, según D-294.4 |
| :267, :571 | 29 con *backoff*: decisión de Melora, no oficial |
| :284-297 | Remitir a la tabla completa; 4 por método (:288) |
| :294 | Reintentar ante 14: medido |
| :332 | `subscriber` no se guarda |
| :375, :543-545 | Una sola cifra, de §2, como presupuesto interno |
| :473, :488 | Según D-294.8 |
| :532, :565 | Hay `unconfirmed` y ventana |
| :548 | Plazos de §6 |
| :655 | Se descartan, sin envío final |

Fuera de la lista pedida, por si la aceptación lo recoge: `0014:107`† (D-294.8) y el comentario `lastfm_client.py:4`, que se actualiza al tocar el código.

## Preguntas para el owner

- **Q1. D-67 frente a M22.** D-67 pide 20/80 y adaptarse dinámicamente. Este ADR lo aplaza a M23, cuando exista tráfico de fondo que compita; en M22 hay disyuntor, *backoff* e intervalo fijo interno. ¿Se acepta? Si no, entra en M22 un gestor sin tráfico real con el que calibrarlo.
- **Q2. Revincular con otra cuenta, más allá de «lo pendiente» de D-293.7.** Propongo descartar también `unconfirmed` y quitar de «Recently scrobbled» lo entregado a la cuenta anterior. ¿De acuerdo?
- **Q3. Loves que Melora deja de intentar.** Propongo que no cuenten en «N descartados», que queden sólo en registros y que la hoja de desvincular hable sólo de scrobbles. D-293.5 no distingue.

## Queda abierto

- **M14** (§6), **M13** (D-293.15 y D-294.2 se revisan con las escuchas reales).
- Si Last.fm deduplica; umbrales de 3, 4, 5; cifra del 29; caducidad de Now Playing `[no medible]`.
- Consecuencia de D-293.7 que conviene tener presente: una escucha sin conexión empezada durante `auth_error` y recibida tras revincular tiene `started_at` anterior al `linked_at` nuevo y no se encola.
- Un lote rechazado entero por 6 o 13 descarta también sus filas buenas: sólo importa tras una caída, con lotes grandes, y se ve en «N descartados». No se parte el lote en M22 `[PROPIA]`.
- **Para la especificación:** contrato de Now Playing y de lectura y reintento, máquina de la cola de love, evento SSE de recuentos, nombre de la orden de CLI, valores de *backoff* y configuración.

## Consecuencias

- **Positivas:** ningún camino de código reenvía automáticamente lo que pudo llegar; lo desconocido cae a `unconfirmed`; ninguna llamada de red en una transacción ni en la reproducción; un 26 sobrevive a reinicios.
- **Negativas:** el worker puede descifrar todas las `sk` (§1); una anomalía del parser deja filas «sin confirmar» a mano del usuario; ritmo sin coordinar entre procesos; orden de CLI para levantar un 26 hasta M24b.

## Validación / revisión

- M14 ⇒ §6. Last.fm cambia la forma JSON ⇒ crecen los `unconfirmed`: hay que vigilar esa métrica.
- M23 añade lecturas de fondo ⇒ se revisa §2 con reparto y ritmo adaptativo.
- M22b ⇒ `lastfm_love_sent` es la base del estado anti-bucles; ver `0012:235-239`.

## Enmienda 2026-12-11 (D-459): Last.fm exige Pro

Desde ~2026-12-01 Last.fm devuelve el **error 33** («Pro Required») a toda llamada salvo scrobble, now playing y autenticación cuando el dueño de la clave de API no tiene Last.fm Pro (`docs/research/lastfm-pro-alternatives.md`). Antes de esta enmienda Melora trataba el 33 en lectura como `unreadable` y, en love/unlove, como rechazo definitivo que **borraba** la fila de la cola. Plan: `docs/plans/lastfm-pro-required-notice.md`; implementado entre `f0cdbb15` y `35f1873c`. Lo que no se menciona sigue vigente. Las lecturas van en la enmienda de ADR-0035 y el motivo de pausa de la sincronización de loved en la de ADR-0037.

### Enmienda a §2: un estado «Pro requerido», ortogonal a la parada y al disyuntor

- **No es un `stop_reason` ni un disyuntor** `[PROPIA]`. `is_stopped` apaga también los envíos, Now Playing y auth, y `stop_reason` tiene un CHECK y un significado que los clientes instalados ya interpretan. El 33 no se arregla con `clear-stop` ni esperando, y **no debe frenar el scrobbling ni Now Playing** `[OWNER D-459.1]`.
- **Migración 0088**, tres columnas nullable en la fila única `lastfm_instance_state`: `pro_required_since`, `pro_probe_due_at` y `love_reconcile_requested_at`. CHECK `ck_lastfm_instance_state_pro_pair`: `(pro_required_since IS NULL) = (pro_probe_due_at IS NULL)`. **Sin GRANT nuevo:** el `SELECT, UPDATE` de §1 sobre `lastfm_instance_state` (ambos roles) cubre las columnas. La 0088 siembra `love_reconcile_requested_at = now()` una vez (enmienda a §7) `[REPO]`.
- **`GateState`** gana `pro_required` (`pro_required_since IS NOT NULL`) y `reads_allowed`. En el código **`reads_allowed` es sólo `not pro_required`** (`gate.py:66-68`); la parada y el disyuntor se siguen comprobando aparte donde ya se comprobaban (p. ej. `SignalReader._gate_allows_requests`). Los predicados de envío **no cambian** `[REPO]`.
- **Scrobble y Now Playing no se ven afectados.** Para `track.scrobble` y `track.updateNowPlaying` el 33 no se reinterpreta: la clasificación nueva sólo aplica a `track.love`/`track.unlove` (`_PRO_REQUIRED_WRITE_METHODS`, `lastfm_client.py:103`). El emisor sigue enviando scrobbles con el aviso puesto, y al elegir usuario **no mira la cola de love** mientras dure (`_next_user_with_turn(include_loves=not state.pro_required)`): si la mirara, un usuario con loves retenidos y sin scrobbles se llevaría el turno sin consumirlo y dejaría sin turno a los demás `[REPO]`.
- **Detección:** un 33 en lectura (worker) o en love/unlove (emisor) llama a `record_pro_required()`: `UPDATE … SET pro_required_since = now(), pro_probe_due_at = now() + cadencia WHERE id = 1 AND pro_required_since IS NULL RETURNING 1`. Sólo quien hace la transición escribe `lastfm.pro_required.detected` (WARNING): una línea por episodio. Nunca pasa por `record_auth_failure` `[REPO]`.
- **Sonda única, cada 6 h** `[PROPIA]`: `PRO_PROBE_CADENCE_SECONDS = 6 h`, con el *jitter* de hasta +20 % de la puerta (unas 4 llamadas al día). Método `artist.getTopTags` con `artist="The Beatles"`: lectura sin firma, de un artista fijo y **sin datos de ningún usuario**; `auth.getToken` no sirve porque es libre sin Pro. La lanza el worker desde `SignalReader._gate_allows_requests` cuando `reads_allowed` es falso, **y sólo si la puerta no está parada ni con el disyuntor abierto** (esas dos salen antes, `signal_reader.py:357-358`). La reserva va en base (`UPDATE … SET pro_probe_due_at = now() + cadencia WHERE id = 1 AND pro_required_since IS NOT NULL AND pro_probe_due_at <= now() RETURNING 1`), así que ni un reinicio ni dos workers la multiplican; después toma `pacer.exclusive()`, y si no lo consigue esa sonda se pierde hasta la siguiente ventana. Resultados: **200** ⇒ `clear_pro_required()`; **33** ⇒ nada (la siguiente ya quedó reservada); **29, 26, 10** ⇒ a la puerta como cualquier lectura (`record_auth_failure`); otro ⇒ nada `[REPO]`.
- **`clear_pro_required()`**, en una transacción y **sólo si el aviso estaba puesto** (`WHERE pro_required_since IS NOT NULL`): pone a NULL las dos columnas del aviso, pide la reconciliación (`love_reconcile_requested_at = now()`) y refresca los love retenidos (enmienda a §7). Escribe `lastfm.pro_required.cleared` (WARNING) `[REPO]`.
- **El Test de Administración detecta y limpia** (`POST /api/v1/admin/providers/lastfm/test`, el «comprobar de nuevo» del owner; sin CLI): tras un `auth.getToken` correcto hace **siempre** la misma sonda. 200 ⇒ `clear_pro_required()` y `ok`; 33 ⇒ `record_pro_required()` y `failed` con `reason="pro_required"`; 29, 26, 10 ⇒ a la puerta. No devuelve `not_run` por Pro (`provider_probes.py:115-148`) `[REPO]`.
- **Contrato de API, sólo aditivo**: ningún valor nuevo en un campo que el cliente instalado use para elegir tipo o estado `[REPO]`.
  - `GET /api/v1/admin/providers`, objeto `gate` de `lastfm`: clave nueva `pro_required_since` (ISO o `null`). `stop_reason` no cambia.
  - `GET /api/v1/me/integrations/lastfm`, objeto `instance`: clave nueva `pro_required` (bool). `instance.state` no se toca.
  - El mismo endpoint: `loved_sync.paused_reason = "lastfm_pro_required"` (enmienda de ADR-0037) y `personalization.reason_code = "lastfm_pro_required"` (enmienda de ADR-0035).
  - El Test: `result="failed"` con `reason="pro_required"`; un cliente anterior lo muestra como problema desconocido.
- **Alternativas.** (a) **Un `stop_reason` más:** pararía el scrobbling, contra D-459. (b) **Reutilizar los códigos de puerta de love (26, 29, 10) o `INSTANCE_REJECTED`:** reencolan y abren el disyuntor o la parada para todo. (c) **Sonda con `auth.getToken`:** no distingue una clave sin Pro.

### Enmienda a §6: la fila «otro entero» ya no incluye el 33 en love/unlove

En la tabla de §6, el 33 en `track.love`/`track.unlove` deja de ser «se borra de la cola»: se clasifica `LastFmErrorKind.PRO_REQUIRED` con `Delivery.NOT_SENT` y la fila se retiene (enmienda a §7). En `track.scrobble` y Now Playing el 33 sigue en la fila «otro entero» `[REPO]`.

### Enmienda a §7: love retenido, sin caducidad, y reconciliación con los likes de Melora

- **El 33 en love/unlove retiene la fila, no la rechaza** `[OWNER D-459.5]`. `plan_love_outcome` devuelve un reencolado con `gate_error_code=33` (`love_outcome.py:56-58`): la fila vuelve a `pending` y **no se borra**, y el emisor marca la puerta. `lastfm_love_sent` queda como lo dejó el reclamo (con `love`, escrita antes de la llamada; repetir un love es inocuo `[MEDIDO M10]`). Mientras dure «Pro requerido» el emisor no entra en el bloque de love `[REPO]`.
- **«Sólo el estado final»** `[OWNER D-459.5]` ya lo da el esquema: la fila es única por `(user_id, track_id)` y el *upsert* sustituye la acción. Un like y un unlike seguidos mientras está retenido dejan un `unlove` que, sin fila en `lastfm_love_sent`, se borra sin llamar.
- **Sin caducidad de 14 días mientras dure «Pro requerido».** Las dos consultas de caducidad por `created_at` (`_DELETE_EXPIRED` en `claim_next` y `expire_by_window` del purgador) llevan `AND NOT EXISTS (SELECT 1 FROM lastfm_instance_state WHERE id = 1 AND pro_required_since IS NOT NULL)` (`love_queue_store.py:40-46, 93`). **Al limpiar el aviso**, en la misma transacción de `clear_pro_required`: `UPDATE lastfm_love_queue SET created_at = now(), next_attempt_at = now() WHERE state = 'pending'`; sin ello, lo retenido más de la ventana caducaría en la primera pasada del purgador `[REPO]`. Sin estado `held` ni migración de la cola: la retención la dan la puerta y esta excepción `[PROPIA]`.
- **Reconciliación automática** `[OWNER D-459.8]`: `track_like` es la copia de verdad. El **estado efectivo** en Last.fm de un `(usuario, pista)` es la `action` de su fila en la cola si la hay (la última intención del usuario); si no, «amado» si hay fila en `lastfm_love_sent`, y «no amado» si no la hay. La reconciliación encola **sólo la diferencia** y **no llama a Last.fm**; envía el emisor de siempre. Nunca mira lo que Last.fm tiene: el sentido Last.fm → Melora es de ADR-0037.
  - **Dónde:** un paso al principio de `LovedSyncRunner.run_turn`, en el proceso **`api`**, con rol app y bajo el cerrojo consultivo 13, antes de la fase A (`loved_sync_runner.py:149, 172-199`). No en el worker: no tiene `INSERT` en `lastfm_love_queue` (§1) ni lectura del catálogo para los nombres; de `track_like` sólo lee `(user_id, track_id)` desde la 0046 (ADR-0037 §1). Cero GRANT nuevos `[PROPIA]`.
  - **Cómo:** dos sentencias por conjuntos para todos los usuarios, una de loves y otra de unloves (`love_reconcile.py:23-49`), `INSERT … SELECT … ON CONFLICT (user_id, track_id) DO NOTHING`, **nunca** el *upsert* de `enqueue_love`: una intención ya encolada por el usuario gana siempre, también si cambia mientras corre la pasada. Pista viva (`merged_into_id IS NULL`, con `FOR KEY SHARE OF t`, lo que hace `lock_live_track_id`).
    - **love que falta:** `track_like` de un usuario con fila en `lastfm_link` (`linked` o `auth_error`), sin fila en la cola ni en `lastfm_love_sent`; nombres del `JOIN` `track` + `artist` por `primary_artist_id`.
    - **unlove que falta:** fila en `lastfm_love_sent` sin `track_like`, sin fila en la cola; se encola sin nombres y sale con los de `lastfm_love_sent`, como manda §7.
  - **Disparo:** la marca duradera `love_reconcile_requested_at` (enmienda a §2). La ponen **sólo** la migración 0088 (una vez; cubre «el owner paga Pro antes de desplegar») y `clear_pro_required()` (sonda o Test). La pasada la consume sólo si `reads_allowed` (con «Pro requerido» no se encola nada: quedaría retenido sin aportar), con `… SET love_reconcile_requested_at = NULL WHERE id = 1 AND love_reconcile_requested_at = :leida`; si otra recuperación la volvió a poner, no casa y se repite en el turno siguiente. Un fallo deja la marca puesta.
  - **Idempotente por construcción:** tras una pasada cada diferencia tiene su fila en la cola. El log lleva sólo recuentos (usuarios, loves, unloves), nunca nombres.
  - **Likes perdidos desde el 1-dic:** los encuentra la primera pasada con Pro, sin comando aparte: un love rechazado borró su `lastfm_love_sent` (queda like sin fila) y un unlove rechazado no la borró (queda fila sin like).
- **Se envían también los likes anteriores al vínculo: esto DEROGA D-294.1 en ese punto** `[OWNER D-459.11]`. La reconciliación **no** lleva la cota `liked_at >= linked_at`. Lo que deja de valer de este §7:
  - «Con eso D-294.1 sale solo: un like anterior a vincular no tiene fila, y un unlike suyo no hace nada»: tras la reconciliación ese like **se envía**, tiene fila en `lastfm_love_sent`, y su unlike envía `unlove`;
  - «tras desvincular, un like anterior vuelve a ser "anterior a vincular"»: tras revincular, la siguiente pasada de reconciliación lo vuelve a enviar.

  **Sigue vigente** «sólo se envía `unlove` si hay fila en `lastfm_love_sent`» —lo que no se llevó no se retira—, y con ella la alternativa (b) sigue descartada: el unlove de la reconciliación parte de esa tabla. Los likes importados de Last.fm no se reenvían porque ya traen su fila de enviados (ADR-0037 §2). **Riesgo aceptado** `[OWNER D-459.11]`: la primera pasada puede encolar muchos; la cola se drena a su ritmo.
- **Abierto, frente a D-459.11.** La ficha dice «al vincular y al reconciliar». **Hoy vincular no pone la marca**: sólo la ponen la 0088 y `clear_pro_required`, y esta última sólo actúa si el aviso estaba puesto (un Test con 200 sin aviso previo no pide reconciliación). Así que quien vincule después de consumida la siembra, sin un episodio de Pro de por medio, no ve enviados sus likes anteriores hasta la siguiente marca. Falta decidir el disparo al vincular `[REPO]`.
