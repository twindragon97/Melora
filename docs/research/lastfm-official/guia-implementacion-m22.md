# M22, scrobbling a Last.fm: guía de implementación

Fecha: 2026-10-30 · Autor: `system-architect` · Origen: petición del owner de juntar los informes en un documento para implementar.
**Esto no es ADR ni especificación:** no decide nada que no esté ya decidido. Lo que falta decidir está en §5 y es una pregunta.

Informes de los que sale (se citan como `a §6.3`, `b §5.2`, etc.): [a](a-auth-signing-errors.md) autenticación, firma y errores · [b](b-scrobbling.md) scrobbling y Now Playing · [c](c-loved-user-library.md) loved y datos de usuario · [d](d-terms-limits-catalog.md) condiciones y límites · [inv](../../discovery/m22-scrobbling-inventory.md) inventario del código (C1-C9, A1-A5).

---

## 0. Cómo leer esto

| Marca | Significa |
|---|---|
| `[OFICIAL]` | Lo dice una página de `last.fm/api` o de `last.fm/legal` |
| `[AUSENTE]` | Variante de la anterior: se preguntó a la página y no lo trata. Es ausencia de mención, no una prohibición |
| `[TERCEROS]` | Código ajeno o foro, incluido `support.last.fm` sin marca de personal |
| `[INFERENCIA]` | Razonamiento nuestro; Last.fm no lo dice |
| `[DECISIÓN OWNER]` | Vinculante. Se cita como D-293.N, D-167, D-290 |
| `[MEDIDO]` | Comprobado en este proyecto con Last.fm real (M21, D-290, D-291) |
| `[A MEDIR]` | Sólo se sabe con una llamada real: §4, con su identificador (M1, M2…) |
| `[PROPUESTA]` | Lo que yo haría. No está decidido: lo cierra el ADR o el owner |

Lo que no lleva marca y cita `fichero:línea` es un hecho del repositorio.

**Tres límites de la evidencia:**

1. **Citas recortadas.** La herramienta de lectura de los informes pasa la página por un modelo intermedio y recorta cada cita a unos 125 caracteres. Por eso **ninguna cita de aquí es una frase necesariamente completa**: las que van con `…` están cortadas a la vista, y las demás pueden estarlo igual. Sirven para decidir, no como facsímil; antes de citar una frase en un contrato hay que abrir la página (a §0, b §0, c §0, d §0). `timestamp[i]`, por ejemplo, está cortada (b §3).
2. **Nada de lo de Last.fm se ha observado en una respuesta de escritura.** M21 sólo ejercitó `auth.*` con valores ASCII. Todos los informes se hicieron sin credenciales.
3. **Las líneas de código.** He comprobado yo `lastfm_client.py:24-53` y su lista de símbolos, `0044_lastfm_link.py:74-81,150-163`, `lastfm_callback.py`, `0012:148-203,278-319` y las líneas de ADR-0033 citadas. Las demás vienen del inventario y de los informes, del mismo día, con el árbol limpio: confírmelas quien las vaya a tocar.

---

## 1. Lo esencial en una página

### Qué dice Last.fm que hay que hacer

1. **Cuándo cuenta.** Pista de más de 30 s, reproducida la mitad o 4 minutos, lo que ocurra antes `[OFICIAL, b §1]`. Es D-167 y ya está en `playback/rules.py:46-56`.
2. **Dos llamadas por pista.** *"For every track a user listens to the client should send a track.updateNowPlaying request and a track.scrobble request."* `[OFICIAL, b §1]`. Now Playing es *"optional … but recommended"*, se manda al empezar, y si falla no se reintenta `[OFICIAL, b §2]`.
3. **`timestamp` es cuándo empezó a sonar,** en UNIX y UTC `[OFICIAL, cortada, b §3]`.
4. **POST, cuerpo de formulario, UTF-8, autenticado con `sk`,** hasta 50 por petición, y en lote notación `[i]` `[OFICIAL, b §3]`.
5. **Firma:** nombres ordenados por tabla ASCII, `<nombre><valor>` sin `format` ni `callback`, secreto al final, MD5 de los bytes UTF-8 `[OFICIAL, a §5.1]`.
6. **Respuesta:** un 200 no significa éxito, hay que mirar el contenido `[OFICIAL, b §8]`. Un scrobble filtrado no es un error: va en `status="ok"` con `ignored` y un código `[OFICIAL, b §6]`.
7. **Reintentar scrobbles:** sólo 11 y 16; 9 tras reautenticar; *"All other error codes … should not be retried."* `[OFICIAL, b §8]`. La página de códigos contradice esto para el 8 (§2.3).
8. **Guardar para reintentar:** recomienda una caché que sobreviva a reinicios y enviar en orden, antes lo cacheado que lo nuevo `[OFICIAL, b §8]`.
9. **Correcciones:** no aplicarlas sola; *"Most clients will simply ignore corrections."* `[OFICIAL, b §6]`.
10. **Uso:** `User-Agent` identificable en todas las peticiones; se puede suspender a quien haga *"several calls per second"* de forma continuada. **No hay cifra publicada** `[OFICIAL, a §5.2; d §2.9]`.

**Melora añade por encima** `[DECISIÓN OWNER]`: lo que pudo llegar no se reenvía (D-293.3), ventana de 14 días (D-293.6), nada de lo empezado antes de vincular (D-293.7), lo ignorado sólo en registros (D-293.16), lo privado nunca sale (D-293.2).

### Los diez errores que más daño harían

Por orden de cuánto cuesta deshacerlos.

| # | Error | Por qué duele | Dónde se evita |
|---|---|---|---|
| 1 | **Reenviar lo que pudo llegar.** Un timeout tras enviar, una fila en `sending` tras caerse el worker, **o una respuesta que nuestro parser no entiende**, tratados como «falló, reintenta» | Duplicado permanente en un perfil público, sin método para borrarlo `[OFICIAL, ausente; d §3]` | §3.4 |
| 2 | **Filtrar lo privado:** deducir Now Playing del *ticket* de audio, o enviarlo en sesión privada | Expone lo que el usuario pidió ocultar | §3.5 |
| 3 | **Entregar escuchas de la cuenta A en el perfil de B** al revincular con otra cuenta | Datos en la cuenta de otra persona. C7 | §3.3, §3.9 |
| 4 | **Enviar los Me gusta anteriores a vincular,** o que un `unlove` borre un love hecho en Last.fm | Cambia a la vista de todos y a mano en un perfil público | §3.6, §5 O1 |
| 5 | **Registrar la `sk`,** la firma o el cuerpo de la petición | Credencial sin caducidad por defecto `[OFICIAL, a §4]` | §3.1 |
| 6 | **Tratar el 29 por usuario** o inventar un ritmo «oficial». El 29 es por IP y el 26 por cuenta | Clave suspendida: se cae toda la instancia | §3.2 |
| 7 | **Dar por supuesta la forma del JSON** (`@attr`, objeto o array, números). No está documentada para estos métodos | Un parser rígido convierte un éxito en un fallo, y eso lleva al error 1 | §3.4, M3-M5 |
| 8 | **Firmar sin distinguir mayúsculas.** `albumArtist[0]` va antes que `album[0]`, y `artist[10]` antes que `artist[1]` | Error 13 en cuanto un lote pase de 10, o al añadir un opcional | §3.1 |
| 9 | **Reintentar errores permanentes** (2, 3, 5, 6, 7, 27, un 400) como hoy, o agrupar 4, 9 y 15 | Gasta cuota sin fin; una sesión revocada parecería un fallo de instancia | §3.1 |
| 10 | **Presentar como oficial lo inferido:** que revocar da 9, que love es idempotente, que la respuesta viene en orden | Se construye encima de algo que nadie ha comprobado | §4 |

---

## 2. Referencia del protocolo

### 2.1 Firma

| Regla | Marca | Nota para Melora |
|---|---|---|
| Ordenar nombres de parámetro, concatenar `<nombre><valor>` | `[OFICIAL, a §5.1]` | `sign_params`, `lastfm_client.py:83-88` |
| **En arrays, orden de tabla ASCII:** *"artist[10] comes before artist[1]"* | `[OFICIAL, sólo en track.scrobble, a §5.1]` | Las guías dicen *alphabetically*; manda esta. `sorted()` de Python ya la cumple, **pero ninguna prueba lo fija** (a H7) |
| Mayúscula antes que `[`: `albumArtist[0]` < `album[0]`, `trackNumber[0]` < `track[0]` | `[INFERENCIA, calculada; a §5.1]` | Va en el vector de prueba |
| Excluir `format` y `callback`; `api_sig` se añade después | `[OFICIAL]` | `:47`, ya correcto (a §7.1) |
| Parámetros en UTF-8, secreto al final, MD5 hexadecimal | `[OFICIAL]` | Vector oficial: `md5("api_keyxxxxxxxxxxmethodauth.getSessiontokenyyyyyyilovecher")` |
| Normalización Unicode, parámetros vacíos | `[AUSENTE]` | `[PROPUESTA]` firmar **exactamente** lo que se envía y no enviar opcionales vacíos. **La firma con no-ASCII nunca se ha ejercitado** `[A MEDIR, M3]` |
| `raw` | `[AUSENTE]` entre los excluidos | No se usa |

### 2.2 Transporte

| Tema | Lo oficial | Melora |
|---|---|---|
| URL | `http://ws.audioscrobbler.com/2.0/` en todos los ejemplos; la guía de scrobbling lo escribe como *"must be sent … to http://…"* `[OFICIAL, b §3]` | **Sólo HTTPS** `[DECISIÓN OWNER, D-63]`, `lastfm_client.py:27`. HTTPS está prometido sólo para móvil `[OFICIAL, a §5.2]`. POST de escritura por TLS `[A MEDIR, M1]`. **Sin caída a HTTP** si falla (`0012:64`) |
| Verbo y cuerpo | POST, todo en el cuerpo, `method` incluido; *"form urlencoded parameters"* `[OFICIAL, b §3]` | `data=params` ya lo hace (`:139`). Espacios como `+`, sin medir `[A MEDIR, M3]` |
| `Content-Type` | La guía no nombra la cabecera `[AUSENTE]` | El de formulario que pone httpx |
| `User-Agent` | *"Please use an identifiable User-Agent header on all requests."* `[OFICIAL, a §5.2]` | **Hoy no se manda** (`:79-80`). Deuda de M21, §3.1 |
| Formato | XML por defecto; `format=json` genérico. **Ningún ejemplo JSON para estos métodos** `[OFICIAL, ausente; b §5.2]` | `:134` usa JSON. `[A MEDIR, M3-M5, M7]` |
| Error JSON | `{"error": 10, "message": "…"}`; no sigue las reglas de conversión `[OFICIAL, a §5.3]` | Ya se mira antes que el HTTP (`:166-169`) |
| Cuerpo de love/unlove | `<lfm status="ok">` vacío; en unlove el ejemplo ni existe `[OFICIAL, c §2]` | Éxito = ausencia de error. No analizar ningún campo `[INFERENCIA]` |
| Cuotas | Sin cifra, ventana, `Retry-After` ni cabeceras `[AUSENTE, d §2.9]`. **El «5 req/s» no es oficial** | Ver §3.2. M1 imprime los nombres de las cabeceras por si acaso |

### 2.3 Tabla única de errores

Columnas: qué dice cada página (`errorcodes`; páginas de método; `/api/scrobbling`, que aplica a scrobbles) y, aparte, qué hará Melora y de quién es esa regla. Literales en a §6.1-§6.3 y b §8. La columna «Melora» es **`[PROPUESTA]` salvo que se diga**, hasta que la fije el ADR.

| Código | `errorcodes` | Páginas de método | `/api/scrobbling` | Melora | Base de esa reacción |
|---|---|---|---|---|---|
| **2, 3, 5, 7, 27** | Servicio, método, formato o recurso inválido; 27 *Deprecated* | Igual | No reintentar | `PERMANENT`: no se reintenta. Log con código y mensaje. Alerta al admin (defecto nuestro) | **Oficial** en scrobble; la alerta es nuestra |
| **4** | *"Authentication Failed - You do not have permissions…"* | `getSession` además: *"Invalid authentication token supplied"*. `getMobileSession`: exige POST | No reintentar | **Depende del método.** `auth.getToken`: instancia. `auth.getSession`: token rechazado. **Con `sk`: no se sabe si es instancia o usuario** (a §7.4). Se pausa **sólo a ese usuario**, sin consumir intentos, porque una clave mala ya la cubre el 10 `[INFERENCIA]`. Registrar `code` y `message`, alertar al admin y **no** marcar `auth_error` hasta medir | **Decisión nuestra**: el número no lo resuelve. `[A MEDIR, M14]`. `0012:312` dice instancia |
| **6** | *"Invalid parameters - …"* | `track.love`: *"Invalid track name supplied"* | Ejemplo: *"Missing required parameter artist"*. No reintentar | `PERMANENT`. En scrobble, la petición entera (`[INFERENCIA]`, b §9.6): filas a `dropped`, con `drop_reason = rejected`. Se reduce validando no vacíos antes de enviar | **Oficial** no reintentar; `dropped` nuestro |
| **8** | *"Most likely the backend service failed. Please try again."* | `getToken`, `track.love`: *"Please try again later"*. Lista común: *"Something else went wrong"*, sin pedir nada | **No:** *"All other error codes … should not be retried."* | **Love/unlove:** reintento acotado. **Scrobble: pendiente de §5 O4** | **Contradicción oficial** (a §6.3). `0012:188,:309` lo reintenta |
| **9** | *"Invalid session key - Please re-authenticate"* | Igual | Reautenticar y reintentar | `SESSION_REVOKED`: `auth_error` de ese usuario; sus envíos se paran, sin consumir intentos (`0012:190`). No afecta a nadie más | Reautenticar es **oficial**. **Que una revocación dé 9 es `[INFERENCIA]`** (a H5, §4). `[A MEDIR, M14]` |
| **10** | *"Invalid API key…"* | Igual | No reintentar | Parada de instancia; estado en Administración | **Oficial** no reintentar; parada nuestra (`0012:312`) |
| **11** | *"Service Offline … Try again later."* | Igual | **Sí** | `TRANSIENT`: *backoff* con jitter, consume intentos (D-293.6: 10) | **Oficial**; el *backoff* es nuestro: no hay intervalos documentados (b §9.9) |
| **13** | *"Invalid method signature supplied"* | Igual | No reintentar | No se reintenta. **Una sonda firmada barata (`auth.getToken`) distingue la causa.** Sonda correcta: el defecto está en las filas de ese lote, `dropped`, `rejected`, y alerta. Sonda con 13: secreto malo o firma rota, parada de instancia y alerta, filas en `pending`. Así una fila con un carácter que el firmante trata mal no para a todos los usuarios | **Oficial** no reintentar; lo demás nuestro |
| **14** | *"Unauthorized Token…"* | `getSession` | — | Seguir esperando (ya hecho) | **`[MEDIDO]`**, no descrito |
| **15** | *"This item is not available for streaming."* | `getSession`: *"This token has expired"* | — | En `getSession`, token caducado (ya hecho). En cualquier otro método, `PERMANENT` | Manda la página de método `[INFERENCIA, a §6.2]` |
| **16** | *"…temporarily unavailable, please try again."* | Igual | **Sí** | `TRANSIENT`, como 11 | **Oficial** |
| **26** | *"API Key Suspended…"* | *"Suspended API key … please contact Last.fm"* | No reintentar | **Parada total persistente**, sin reintento automático, alerta. Interviene una persona | **Oficial** no reintentar; parada nuestra (`0012:310`) |
| **29** | *"Rate Limit Exceded - Your IP has made too many requests…"* (sic) | Igual | La guía **no lo nombra**, luego por su regla general «no» | Disyuntor global de instancia. **No consume intentos.** La petición se repite cuando se reabre | **Decisión nuestra** (D-67, `0012:190,:308`): la petición no está mal formada y el motivo es el ritmo `[INFERENCIA]`. `[TERCEROS]` pylast lo lista como reintentable |
| **1, 12, 17-25, desconocido** | Sin uso, radio | — | No reintentar | `PERMANENT`, log | **Oficial** por la regla general |
| **Now Playing, cualquier fallo** | — | — | *"should not be retried."* | Se descarta. Sólo cuentan 26 y 29 para el disyuntor | **Oficial** |
| **HTTP sin error legible** | — | — | *"you must inspect the content"*; un 400 repetido da lo mismo | 400: `PERMANENT`. 5xx u otro sin cuerpo legible **en scrobble: `unconfirmed`**, pudo aplicarse | **Oficial** el 400; lo demás nuestro, por D-293.3 |
| **Fallo antes de enviar** (DNS, conexión, TLS) | — | — | Causa contemplada para guardar y reintentar | `TRANSIENT` en scrobble: vuelve a `pending` (`0012:159`). Fallo TLS no consume intentos (`0012:190`) | Nuestra |
| **Timeout con cuerpo enviado, o respuesta ilegible** | — | — | `[AUSENTE, b §9.8]` | **Scrobble: `unconfirmed`, sin reenvío** | **`[DECISIÓN OWNER, D-293.3]`**. Tensa con la recomendación general de reintentar (b §11.1); es consciente, no se cambia |

**Ignorados dentro de un `ok`** (no son errores `[OFICIAL, b §6]`): 0 ninguno, 1 artista, 2 pista, 3 demasiado antiguo, 4 demasiado nuevo, 5 límite diario. *"We may add additional ignored codes"*: uno desconocido no debe romper. El texto puede venir vacío `[TERCEROS, b §6]`: decide el código. Sin cifras para 3, 4 y 5 `[AUSENTE]`; los «14 días» y «2800 al día» son de terceros (b §9). Melora: **sólo registros** `[DECISIÓN OWNER, D-293.16]`; el 5, §5 O5.

---

## 3. Componentes de M22

Abreviaturas del inventario: `S:` = `MeloraServer/src/melora/`, `C:` = `MeloraClient/lib/`, `MIG:` = `S:migrations/versions/`, `M:` = `Melora UI-UX Design/Melora App.dc.html`, `0012`/`0022`/`0033` = ADR.

### 3.1 Cliente de API con `sk` y mapa de errores

- **Qué hace.** Es la única salida a `ws.audioscrobbler.com`: firma, envía, clasifica. Nuevos métodos: `track.scrobble`, `track.updateNowPlaying`, `track.love`, `track.unlove`.
- **Qué exige Last.fm.** §2.1, §2.2, §2.3.
- **Qué decidió el owner.** Nombres como en Melora, sin correcciones (D-293.15). `chosenByUser` no se envía (D-293.10). HTTPS (D-63).
- **Qué hay hoy.** `S:providers/lastfm_client.py`: `sign_params` `:83-88`, correcto; `_call(method, extra)` `:131` no acepta `sk`; `_UNSIGNED_PARAMS` `:47`; `format=json` `:134`; `_TOKEN_INVALID = {4, 9, 15}` `:51`; `_INSTANCE_REJECTED = {10, 13, 26}` `:53`; todo lo demás `UNAVAILABLE` `:181`; red `:144`, plazo `:154,:160`. Plazo total 8 s `:40`. El comentario de cabecera `:4` dice «sólo auth».
- **Qué hay que construir.**
  1. **Deuda de M21, antes de cualquier escritura:**
     - `User-Agent` identificable en `build_lastfm_http_client` (`:79-80`), con el patrón de `S:providers/musicbrainz.py:87-90` (a H1).
     - **Errores permanentes:** hoy 2, 3, 5, 6, 7, 27 y un 400 caen en `UNAVAILABLE` y `link_service.py:65,249` los reintenta cada 60 s hasta que caduca el pendiente (a H3). Nueva categoría `PERMANENT`.
     - **4/9/15 separados por método** (a §7.4): con `auth.getToken`, 4 es de instancia; con `auth.getSession`, 4 y 15 son token rechazado; con `sk`, 9 es `SESSION_REVOKED` y 4 lo de §2.3. El mapa recibe el método; el número solo no basta.
     - Dejar escrita en comentario la contradicción del 15 (a §7.1).
  2. Categorías separadas donde hoy todo es `UNAVAILABLE`: `RATE_LIMITED` (29), `TRANSIENT` (11, 16 y red antes de enviar), `OPERATION_FAILED` (8, para decidir por método), `SUSPENDED` (26).
  3. `_call` con `sk` opcional. **El resultado de red debe decir si la petición pudo llegar:** hoy `:144` lo aplasta todo en `UNAVAILABLE`, y §3.4 necesita distinguir conexión o TLS (no llegó) de escritura o lectura agotada, cuerpo por encima del plazo o 5xx (pudo llegar). **Sin esto no se puede cumplir D-293.3.**
  4. Parser de `track.scrobble` **escrito desde la respuesta medida**, no antes (M3-M5). `[INFERENCIA, b §5.2]` tolerante: `@attr` o atributos directos, objeto o array, `#text` vacío o ausente, números como cadena, ambas mayúsculas (`ignoredMessage`/`ignoredmessage`, `albumArtist`/`albumartist`).
  5. Registro de fallos: **código y `message`, nunca la petición** `[PROPUESTA]`. Hoy `message` se descarta (`:6-8,:64`), y sin él no se distingue el 4. Last.fm recomienda registrar los fallos `[OFICIAL, a §5.3]`. Revisar que `message` no eche de vuelta parámetros, por M1.
  6. `duration[i]` en segundos: Melora tiene ms, redondeo `[AUSENTE]`. `[PROPUESTA]` entero truncado. `timestamp` en segundos enteros UTC desde `started_at`.
- **Errores a evitar.** Registrar la `sk` o `api_sig`. Cambiar el camino de M21 sin ejecutar sus pruebas. Enviar `autocorrect` en love (no existe, c §2; `0012:203` lo menciona). Enviar opcionales vacíos.
- **Cómo se prueba.** Unitarias (`tests/unit tests/architecture`): vector oficial `ilovecher`; lote con `artist[10]`, `albumArtist[0]`, `trackNumber[0]` y no-ASCII, comprobando la cadena concatenada; `format` fuera; mapa de errores por método, tabla completa de §2.3; `User-Agent` presente; respuesta real grabada de §4 como *fixture*; `repr`, logs y excepciones sin `sk` (`0012:410`, regresión obligatoria).

### 3.2 Limitador global, disyuntor del 29 y parada del 26

- **Qué hace.** Es una sola puerta para toda la instancia: ritmo, disyuntor y parada.
- **Qué exige Last.fm.** Límites aplicados y no eludibles (ToS 4.4 `[OFICIAL, d §2.9]`). *"several calls per second"* continuado puede suspender. 29 es por IP y 26 por aplicación. **Sin ninguna cifra.** Ojo: el host comparte IP con todo lo que salga de él.
- **Qué decidió el owner.** D-67 (reparto 20/80, equidad, disyuntor), en ADR-0012 §7. `0033:203` lo aplazó a M22/M23. **Cuánto entra en M22 es A2.**
- **Qué hay hoy.** Nada (`grep budget_manager` en `src`: 0, inv #16). `MAX_CONCURRENT_LASTFM_CALLS = 4` en `link_service.py:72`, y el sondeo llega a ~2 llamadas/s (a §7.2).
- **Qué hay que construir.** `[PROPUESTA]` lo mínimo que cumple el invariante; el resto del gestor (clases P3-P5, equidad completa) es de M22b y M23 y no hace falta para el tráfico de M22:
  1. **Estado de instancia persistente en PostgreSQL:** `suspended_at` (26), `paused_until` (29), con contador de fallos consecutivos. Si está sólo en memoria, un reinicio borra una suspensión, y api y worker no lo comparten (C6).
  2. **26:** parada total hasta que el admin la levante. Ninguna petición, tampoco auth.
  3. **29:** para el fondo, *backoff* exponencial con jitter, se reabre con una petición de sonda. `0012:308` preserva lo interactivo contra la reserva; decidir en A2 si M22 lo aplica o lo para todo, porque con el 29 ya recibido seguir enviando es arriesgado `[INFERENCIA]`.
  4. **Ritmo:** intervalo mínimo entre peticiones del worker y concurrencia configurables, con valor inicial por debajo de «several calls per second», documentado como **presupuesto interno, no límite de Last.fm** (`0012:300`). AIMD completo, si A2 lo pide.
  5. Turnos por usuario dentro del fondo, para que el lote de uno no acapare (`0012:295`).
- **Errores a evitar.** Escribir «5 req/s» en código o documentos: `lastfm.md:375` y `:543-545` ya se contradicen entre sí con cifras propias (a §7.2). Contar por usuario. Reintentar el 26. Que el 29 consuma intentos y acabe en `dropped`. Que quede una vía que no pase por aquí: `0012:91` pide una prueba de arquitectura de que nadie más abre esa conexión.
- **Cómo se prueba.** Unitarias con reloj falso: 29 abre, sonda cierra, racha reinicia. Integración: el 26 sobrevive a un reinicio y lo ve otro proceso. Prueba de arquitectura de `0012:91`. No se provoca un 29 real.

### 3.3 Contabilizar la escucha y encolar

- **Qué hace.** Por cada escucha nueva, deja una fila en el outbox si procede.
- **Qué exige Last.fm.** Criterio de §1, `timestamp` de inicio. Caché y orden son recomendaciones: *"should"*, *"recommended"* `[OFICIAL, b §8]`, y `0012:153` las exagera (§6).
- **Qué decidió el owner.** D-167. Ventana de 14 días **desde `started_at`**, configurable (D-293.6). Lo empezado antes de `linked_at` no se envía; sin vínculo no se encola nada (D-293.7). Cada vuelta que cumple D-167 es un scrobble (D-293.9). Nombres (D-293.15). Lo privado no llega al servidor (D-170, D-173).
- **Qué hay hoy.**
  - Cliente: `C:state/listen_accumulator.dart:167-175` (tiempo sonado), `:205-216` (criterio), `:224-228` (privado). Cola sin conexión de 500 y 30 días, `C:state/listen_outbox.dart:28,:31`.
  - Servidor: `S:playback/rules.py:46-56`; CHECK `ck_listen_counts` `MIG:0023_listen.py:107`; ingesta `S:interfaces/http/routes/listens.py:150-163`, lote de 50 en una transacción; `UNIQUE (user_id, client_listen_id)` `S:playback/listen_store.py:28-38`.
  - Columna `lastfm_link.linked_at`: `MIG:0044_lastfm_link.py:79`.
- **Qué hay que construir.**
  1. Tabla `scrobble_outbox` en la 0045 (§3.7). Columnas de `0012:150`, y la clave es A3. **Nunca con FK a `lastfm_link`:** DM-9 borra esa fila al revincular (`link_store.py:81-83`).
  2. Encolar **sólo con resultado `recorded`** (`listen_store.py:36`), en la misma transacción. Quién llama: A4; orientación, la ruta, como `listen_visibility`, porque `playback` no importa otros módulos (`0022:64-66`).
  3. **Condiciones, las tres al encolar y sólo al encolar:**
     - hay fila de `lastfm_link`. También en `auth_error` `[INFERENCIA de 0012:190 y D-293.7]`: D-293.7 dice que sin vínculo no se encola, y `0012:190` que lo pendiente se entrega si revincula; una sesión revocada sigue siendo un vínculo;
     - `started_at >= linked_at`;
     - `now - started_at <= ventana`. De 14 a 30 días entra en el historial y no en el outbox (`0012:184`).
  4. **Copiar nombres en la fila:** título visible, artista principal (`primary_artist_id`), álbum de la fila o ninguno (`S:interfaces/http/track_row.py:546-551`). Así el worker no necesita permisos sobre catálogo (§3.7) y una fusión posterior no cambia lo que se envía. `duration_s` sale del catálogo (C8, inocuo).
- **Errores a evitar.**
  - Volver a comprobar `started_at >= linked_at` al **enviar**: revincular adelanta `linked_at` y anularía lo que D-293.7 manda entregar con la misma cuenta.
  - Encolar en un reenvío idempotente (`ON CONFLICT`).
  - Consecuencia que hay que aceptar `[INFERENCIA]`: una escucha sin conexión empezada durante `auth_error` y recibida tras revincular tiene `started_at` anterior al `linked_at` nuevo y no se encola. Es la lectura literal de D-293.7.
  - Hacer llamadas de red en la transacción de ingesta: *si Last.fm cae, la reproducción no se entera* (`0012:169`).
- **Cómo se prueba.** Integración (pieza de `test-verifier`): reenvío no crea segunda fila; sin vínculo, 0 filas; `started_at` un segundo antes de `linked_at`, 0 filas; `auth_error`, sí encola; 15 días, historial sí y outbox no; repetir la misma pista, dos filas; batería completa por añadir migración (`.claude/rules/server.md`).

### 3.4 Envío por lotes

- **Qué hace.** Turno del worker: toma hasta 50 `pending` de un usuario, los marca, envía y aplica la respuesta.
- **Qué exige Last.fm.** Hasta 50, `[i]` omitible con uno, firma ASCII, *"in order"*. Filtrado por pista. Sin identificador devuelto, y sin que conste deduplicación `[AUSENTE, b §9]`.
- **Qué decidió el owner.** Lote sin respuesta no se reenvía (`unconfirmed`); reintento a mano con aviso (D-293.3). 10 intentos, lápidas 14 días, configurables (D-293.6). **Ignorado sólo en registros, contra la recomendación de contarlo en la tarjeta** (D-293.16): se respeta; el historial de Melora lo conserva y no entra en «N descartados».
- **Qué hay hoy.** Nada. Patrón de bucle en `S:worker/lastfm_link_poll.py:54-58,:117-130`; arranque y apagado sin credenciales `S:worker/main.py:178-210,:188-191,:250-255`; hilos `S:lastfm/link_service.py:71`.
- **Qué hay que construir.**
  1. **Dos transacciones, sin nada abierto durante la llamada:** marcar `sending` (`FOR UPDATE SKIP LOCKED` `[PROPUESTA]`) y confirmar; llamar; aplicar el resultado. Respeta `idle_in_transaction_session_timeout` (`lastfm_client.py:38-39`). Comprobar antes que el vínculo sigue en `linked` y descifrar la `sk` sólo para esta llamada.
  2. **Orden** `[PROPUESTA]`: por `started_at, id`, por usuario. `0012:153` no dice columna. Qué pasa si llega un `timestamp` anterior a otro aceptado: `[AUSENTE, b §9.3]`.
  3. **Tabla de transiciones.** El lote es la unidad (`[INFERENCIA]` que un error afecta a toda la petición, b §9.6):

     | Resultado | Filas |
     |---|---|
     | `ok`, `ignored = 0` | Todas `accepted` |
     | `ok`, `ignored > 0` | Por fila si M5 confirma orden; si no, ver punto 4. Ignoradas: `ignored(code)`, y **un registro** con el código, nunca el nombre de la pista en métricas (`0012:192`) |
     | `ok` no interpretable | **`unconfirmed`:** el servidor dijo que sí y no sabemos a qué |
     | Timeout con cuerpo enviado, HTTP 5xx, plazo agotado leyendo | **`unconfirmed`** (D-293.3) |
     | Fallo antes de enviar, 11, 16 | Vuelven a `pending`, intento +1 (salvo TLS), *backoff* |
     | Error 8 | §5 O4 |
     | 9 | `pending`, sin intento; §3.9 |
     | 4 | `pending`, sin intento; **pausa sólo de ese usuario**, alerta al admin; hasta M14 |
     | 13 | Sonda de §2.3: lote a `dropped`, `rejected`, o parada de instancia con `pending` |
     | 29, 26, 10 | `pending`, sin intento; §3.2 |
     | 2, 3, 5, 6, 7, 27, 400, desconocido | `dropped`, `rejected`, log con código |
     | 10 intentos | `dropped`, `retries_exhausted` (`0012:188`) |
     | Sale de la ventana | `dropped`, `expired` (`0012:187`) |

  4. **Correspondencia fila a fila** `[A MEDIR, M5]`: ninguna página dice que las entradas vengan en orden (b §5.3), y `corrected` y los `timestamp` repetidos de la muestra oficial impiden cruzarlas por contenido. **Si no se confirma,** alternativa `[PROPUESTA]`: cruzar por el `timestamp` que devuelve cada entrada si M5 muestra que es el nuestro, o, en último caso, un lote con `ignored > 0` queda `accepted` entero con el recuento en el registro. El coste sería menor: lo ignorado sólo va a registros (D-293.16), y a lo sumo «Recently scrobbled» mostraría una que Last.fm filtró. Es preferible a reducir a lotes de uno.
  5. **Recuperación al arrancar el worker:** toda fila en `sending` de un turno anterior pasa a **`unconfirmed`**, porque pudo salir `[PROPUESTA, aplicación de D-293.3]`.
  6. **Reintento manual** de `unconfirmed`: `POST` por usuario que las devuelve a `pending`. Disponible mientras estén en ventana; después, `dropped`, `unconfirmed_expired`, **nunca reenvío automático** (`0012:185`).
  7. **Lápidas y purga** (`0012:183,:191`): al llegar a terminal se vacían los nombres; la purga va por lotes, idempotente. **Choque con D-293.8:** §5 O6. Métricas agregadas sin identidad de pista (`0012:192-197`).
- **Errores a evitar.**
  - **Dar por `TRANSIENT` un fallo de lectura.** Es el error 1 de §1.
  - Un parser que lance excepción en un `ok` y acabe en reintento: la excepción del parser es `unconfirmed`.
  - Bloquear al usuario entero por una fila envenenada: `0012:188` avanza la cola.
  - Mezclar usuarios en un lote: la `sk` es por usuario.
  - Usar `user.getRecentTracks` para resolver `unconfirmed`: no es una confirmación contractual, sin identificador (b §9.12).
  - Reescribir nombres con las correcciones (D-293.15).
- **Cómo se prueba.** Unitarias: tabla de transiciones contra un servidor simulado, con la forma real de §4 como *fixture*, incluidos lotes de 1, 2 y 50. Integración: dos workers no toman la misma fila; caída con filas en `sending` lleva a `unconfirmed` y **nunca a reenvío** (mutación obligatoria, exigiendo ver la prueba en rojo). Comprobar que ninguna ruta de código pasa de `unconfirmed` a `pending` salvo la manual.

### 3.5 Now Playing

- **Qué hace.** Publica la pista actual en el perfil, al empezar.
- **Qué exige Last.fm.** Enviar *"as soon as a user starts listening"*; opcional pero recomendado; no reintentar; no afecta a las listas `[OFICIAL, b §2]`. Parámetros `artist`, `track`, opcionales `album`, `duration`. Caducidad y método de retirada `[AUSENTE]`. Puede ignorarse por metadatos malos. Las correcciones no se usan como entrada de un scrobble.
- **Qué decidió el owner.** D-293.2: aviso **nuevo del cliente** al primer `playing` real, una vez por reproducción, sin reintentos ni cola, nunca en sesión privada. Si se activa la sesión privada con el aviso ya enviado, no se retira. Sin envíos al pausar. Enmienda ADR-0022.
- **Qué hay hoy.** Cliente: el acumulador conoce el primer `playing` (`C:state/listen_accumulator.dart:199-201`) y lo privado (`:141-147`), pero sólo emite al cualificar (`:229-238`). Montado en las dos shells (`C:features/shell/mobile_shell.dart:70`, `desktop_shell.dart:164`). Servidor: ninguna ruta.
- **Qué hay que construir.**
  1. **Cliente:** en el primer `playing` de cada reproducción, y si no es privada, un POST sin esperar ni reintentar, con `track_id` únicamente. Cada vuelta de repetir es una reproducción (D-293.9) `[INFERENCIA]`. Un fallo no se ve ni se reintenta; no toca la UI.
  2. **Servidor:** endpoint con sesión (`[PROPUESTA]` `POST /api/v1/me/now-playing`, contrato en la especificación), que devuelve de inmediato y lanza la llamada sin que nadie la espere. Comprueba visibilidad de la pista (`S:interfaces/http/listen_visibility.py:30-33`) y deduce nombres como §3.3. Sin vínculo o en `auth_error`, no hace nada. **No persiste nada ni registra el nombre de la pista:** el servidor no debe ganar un historial de inicios que ADR-0022 evitó.
  3. **Quién envía.** D-293.2 prohíbe la cola, y el worker tiene turno de 5 s (`lastfm_link_poll.py:31`). `[PROPUESTA]` desde `api`, que ya puede leer la `sk` (`0044:153`), pasando por §3.2. Es A2.
  4. **Salto rápido** `[PROPUESTA]`: intervalo mínimo por usuario en el servidor, descartando lo que se pase. Es cuota, y la doc pide *"as soon as"*, no todas.
  5. Aviso del cliente sólo si sabe que hay vínculo `[PROPUESTA]`: un usuario sin Last.fm no debería contar sus inicios al servidor, aunque éste no los guarde.
- **Errores a evitar.** Deducirlo del *ticket* (filtra lo privado, inv P1 B). Comprobar lo privado sólo al arrancar la app en vez de en cada aviso. Refrescar periódicamente (`0012:167`). Esperar a Last.fm antes de reproducir o responder. Mostrar correcciones.
- **Cómo se prueba.** Cliente, `flutter test`: primer `playing` un aviso, pausa y reanudar ninguno, repetir uno más, **sesión privada cero** (mutación con rojo visto). Servidor: sin vínculo no llama; fallo de Last.fm ni reintenta ni falla al cliente; sin fila nueva en ninguna tabla. Owner: ver el perfil al reproducir.

### 3.6 Like ⇒ love, unlike ⇒ unlove

- **Qué hace.** Lleva a Last.fm los cambios de Me gusta posteriores a vincular.
- **Qué exige Last.fm.** Por artista y título; sin `mbid`, `album`, `timestamp`, `autocorrect` ni lotes. Autenticado. Éxito es no recibir error `[OFICIAL, c §2]`. **Idempotencia sin documentar**, igual que qué pasa con una pista desconocida `[AUSENTE, c §2]`. Sin `timestamp`, la fecha del love en Last.fm será la de recepción `[INFERENCIA, c §2]`.
- **Qué decidió el owner.** Sólo cambios posteriores (D-293.4). Like en sesión privada, sí se envía (D-293.12). El prototipo sigue con «Your loved tracks in sync» en «Coming soon» hasta M22b (D-293.1). Nombres (D-293.15).
- **Qué hay hoy.** Un solo punto de escritura: `S:library/like_store.py:27-36`, llamado desde `S:interfaces/http/routes/library.py:494,:517`. `track_like` sólo para app (`MIG:0027_library_saves.py:77`). Sin cola.
- **Qué hay que construir.**
  1. Tabla propia por usuario (no el outbox, `0012:203`). Columnas `[PROPUESTA]`: `user_id`, `track_id`, nombres copiados, acción, estado, intentos, `next_attempt_at`. **Un cambio pendiente por `(user_id, track_id)`:** like y unlike seguidos se reducen al último, sin llamadas de vaivén.
  2. Enganche en las dos líneas de `routes/library.py` (A4), en la misma transacción, **sólo si cambió de verdad** y con vínculo.
  3. **Unlike de un like anterior a vincular:** §5 O1. Si el owner acepta la recomendación, hace falta saber `liked_at` antes de borrar la fila. Alternativa técnica, A6.
  4. Envío por el worker, turno con su propio espacio (clase P1 de `0012:289`). Reintento acotado para 8, 11, 16: aquí lo oficial sí pide *"try again later"* `[OFICIAL, c §2]`.
  5. **Reintentar tras timeout** asume idempotencia sin documentar `[A MEDIR, M9]`. El riesgo es muy inferior al del scrobble: amar dos veces, a lo sumo, no duplica una lista `[INFERENCIA]`.
  6. Unlike: **enviar los mismos nombres que se enviaron al amar.** Se direcciona por nombre (c §5), y si el título cambió en Melora entre tanto, un unlove con el nuevo no acertaría. Por eso A6.
  7. Sesión revocada o sin vínculo: mismo tratamiento que §3.9. Otra cuenta: descartar lo pendiente `[PROPUESTA, extensión de D-293.7]`.
- **Errores a evitar.** Bloquear el Me gusta por la red. Sembrar envíos masivos al vincular (C9). `getCorrection` antes de cada envío: una llamada más por pista, y va contra D-293.15. Prometer «sincronizado» en un texto: es de un solo sentido. Decir que el love es privado: es legible sin autenticación `[INFERENCIA, c §8]`, con sesión privada incluida (D-293.12).
- **Cómo se prueba.** Integración: like y unlike seguidos, una sola llamada final; like anterior a `linked_at`, ninguna; 8, 11, 16 con reintento y tope; error 6, descartado con log. Sin red en la transacción. Owner: el corazón en su perfil.

### 3.7 Permisos del worker y acceso a la `sk`

- **Qué hace.** Da al worker lo que necesita, y nada más, en una migración nueva.
- **Qué exige Last.fm.** Nada: es frontera interna. Mínimo privilegio, `.claude/rules/security.md`.
- **Qué decidió el owner.** 0044 aplicada e inmutable (D-291). No hay decisión de producto.
- **Qué hay hoy.** `MIG:0044_lastfm_link.py:155-159`: `GRANT SELECT (user_id, status), INSERT, DELETE ON lastfm_link` y el comentario «nunca la `sk` cifrada. Sin UPDATE: el worker no cambia vínculos». Es decir, M22 **revierte a propósito un invariante escrito** (C2). El worker ya tiene el llavero (`S:worker/main.py:194-197`) e inserta `sk` cifradas, así que leerla no amplía su capacidad real (inv A1). Tampoco tiene acceso a `listen`, `track_like`, `artist`.
- **Qué hay que construir.** Migración **0045**, si A1 elige GRANT `[PROPUESTA]`:

  | Objeto | Rol | Permiso | Para |
  |---|---|---|---|
  | `lastfm_link` | worker | `SELECT (session_key_ciphertext, session_key_key_version, lastfm_username_key)` | Enviar; comparar cuenta al revincular |
  | `lastfm_link` | worker | `UPDATE (status, status_changed_at)` | Error 9 |
  | `scrobble_outbox`, cola de love | worker | `SELECT, UPDATE, DELETE` | Enviar, purgar, descartar |
  | `scrobble_outbox`, cola de love | app | `SELECT, INSERT, UPDATE, DELETE` | Encolar, reintento manual, recuentos, desvincular |
  | Estado de instancia de §3.2 | ambos | `SELECT, UPDATE` | Si A2 lo pone en PostgreSQL |

  **Lo que no hace falta:** con los nombres copiados al encolar (§3.3, §3.6), el worker no necesita ni `listen`, ni `track_like`, ni catálogo. Si A3 se decide de otra forma, cambia esta tabla.

  Además: las tablas nuevas van en el `TRUNCATE` de `tests/integration/test_owner_bootstrap.py` y en `USER_SCOPED_TABLES` (`S:data/user_scoped_tables.py`). Estados como **tupla literal** con el nombre que busca la prueba de arquitectura. Enmienda en ADR de ADR-0033, porque el comentario de la 0044 deja de ser cierto; **es la 0045 la que lo dice**.
- **Errores a evitar.** Editar la 0044. Dar `SELECT` sobre toda `lastfm_link`. Migrar sin `MELORA_DB_NAME=melora_ci` explícito. Ejecutar sólo las pruebas propias: una pieza con migración ejecuta **toda** la batería.
- **Cómo se prueba.** Integración: con el rol worker, leer `sk` y marcar `auth_error` funciona; `UPDATE` de `lastfm_username` y `SELECT` de `track_like` fallan con permiso denegado. `upgrade` y `downgrade` en `melora_ci`. Prueba `test_owner_bootstrap`.

### 3.8 UI de la tarjeta

- **Qué hace.** Muestra el estado cuando hay algo que atender y la sección de recientes. **Antes de tocarla, léase `docs/architecture/ui-feedback-guide.md`** y cúmplase su §3.
- **Qué exige Last.fm.** Mostrar lo ignorado es opcional (*"if the client wants to show"*, `[OFICIAL, b §6]`). Atribución: ToS 2.7 `[OFICIAL, d §2.4]`, sin cambios: las filas son de Melora, no son datos de Last.fm (`[INFERENCIA]`, D-65).
- **Qué decidió el owner.**
  - **Línea de estado (D-293.5):** sólo cuando hay algo que atender, «N sin confirmar · Reintentar», «N descartados». **Desviación del prototipo que se enseña.** Reintento con aviso de que podría duplicar (D-293.3).
  - **«Recently scrobbled» (D-293.8):** de Melora, últimas 3 escuchas entregadas, reproducibles; oculta si no hay ninguna. UI-Q46 queda cerrada.
  - **Texto vinculado (D-293.13):** el del prototipo.
  - **Fin de «Coming soon» (D-288.2) sólo para scrobbling:** «Automatic scrobbling» se enciende; **«Your loved tracks in sync» sigue en «Coming soon» hasta M22b** (D-293.1); «Recommendations on Home» también (M23).
  - **Sin interruptor (D-293.14):** va a `improvements.md`. Lo ignorado no aparece (D-293.16).
- **Qué hay hoy.** `C:features/lastfm/lastfm_screen.dart:8-9` (recientes «no se pinta hasta M22»), `:307-315`, `:611`, `:648` (ventajas). Textos `C:ui/strings/app_strings.dart:1166` (subtítulo), `:1240-1243`. Modelo `C:domain/lastfm.dart:182-194`. Prototipo `M:673-680`, `M:930`, `M:995`, `M:1495-1503`. Escritorio usa la misma pantalla (D-20, inv #23).
- **Qué hay que construir.**
  1. **Servidor:** lectura por usuario con recuentos y últimas 3 `accepted` con filas de `TrackRow`, siguiendo `merged_into_id`. `POST` del reintento (§3.4.6). Aviso SSE para refrescar: `account.link_changed` ya existe (`worker/main.py:208`), y para los recuentos, en la especificación.
  2. **Cliente:** la línea, la sección y el diálogo. Textos:

     | Lugar | Texto | Origen |
     |---|---|---|
     | Subtítulo | «Melora sends every play to your profile.» / «Melora envía cada escucha a tu perfil.» | `[DECISIÓN OWNER, D-293.13]`, `M:1495` |
     | Línea, ES | «N sin confirmar · Reintentar», «N descartados» | `[DECISIÓN OWNER, D-293.5]` |
     | Línea, EN | «N unconfirmed · Retry», «N discarded» | `[PROPUESTA]` |
     | Diálogo de reintento | «Puede que ya estén en Last.fm. Reintentar podría duplicarlos.» | `[PROPUESTA]`: D-293.3 fija el aviso, no la frase |
     | Título | «Recently scrobbled» / «Scrobbles recientes» | `M:930`, `M:995` |

  3. **Feedback** (guía §3): el reintento responde en el propio control en ≤ 100 ms (R1). Si es optimista, revierte con aviso (R2, R3). La línea es marca persistente, no un *toast* (R4). Enviar a Last.fm nunca se parece a un fallo (R7). Anuncio de accesibilidad y no sólo color (R10). Animaciones con `disableAnimations` **y** `reduceMotion` (R11). Prueba de widget en móvil y escritorio. Registrar la desviación en la guía §3 bis y en el paquete de prueba.
- **Errores a evitar.** Encender «in sync». Añadir un contador de ignorados. Pintar la sección con datos de `user.getRecentTracks` (D-293.8 lo descarta). Pedir a Last.fm al abrir la pantalla (*"try not to hit the API on page load"*). Hacer pruebas con filas a mano: se construyen con `fromJson` y la forma que emite el servidor.
- **Cómo se prueba.** `flutter test` de cada estado: nada que atender, sin línea; `N sin confirmar`; `N descartados`; ambas; reintento correcto y fallido; recientes oculta y con tres. Fidelidad contra el HTML, no contra el resumen. Owner en móvil y escritorio.

### 3.9 Desvincular y revocación

- **Qué hace.** Cierra el ciclo cuando la sesión deja de valer o el usuario se va.
- **Qué exige Last.fm.** Revocar invalida la `sk` *"rendering session keys invalid"* `[OFICIAL, a §4]`. 9 pide reautenticar. **Ninguna página une las dos cosas** `[INFERENCIA, a H5]`, y no hay método para validar una `sk`: sólo se ve al usarla `[INFERENCIA, a §4]`.
- **Qué decidió el owner.** Desvincular con pendientes: se descartan y la hoja dice cuántos (D-293.11, enmienda ADR-0012). Revincular con otra cuenta descarta lo pendiente, con la misma lo entrega (D-293.7). Desvincular desactiva (D-66).
- **Qué hay hoy.** `auth_error` en esquema y cliente (`MIG:0044_lastfm_link.py:46`, `m21-lastfm-link.md:267`), nadie lo pone. Revincular lo sustituye (`S:lastfm/link_store.py:81-83,:198`). `unlink` sólo borra vínculo y pendiente (`link_store.py:328-336`). Borrar usuario: `S:identity/user_deletion.py:98-99`. Hoja: `m21-lastfm-link.md:277-280`. Aviso: `worker/main.py:208`.
- **Qué hay que construir.**
  1. **Error 9:** el mismo turno pone `auth_error`, anuncia `account.link_changed` y para los envíos de ese usuario. Pendientes intactos, sólo actúa la ventana (`0012:190`). En `auth_error` se sigue encolando (§3.3).
  2. **Revincular** (`link_store`, en los dos caminos, api y worker): antes del `DELETE` de DM-9, comparar `lastfm_username_key` antigua y nueva. **Distinta: descartar** outbox y cola de love del usuario, contados como descartados. **Igual: los pendientes siguen** y se entregan. Misma transacción.
  3. **Desvincular:** en la misma transacción que `unlink`, borrar outbox y cola del usuario. El recuento para la hoja se lee antes y debe coincidir. **Lote en vuelo** al desvincular o borrar el usuario: aplicar el resultado no reinserta nada (`0012:400-404`); actualizar 0 filas es correcto.
  4. **Borrar usuario:** tablas en `user_deletion.py`.
  5. **Hoja:** «Se descartarán N scrobbles pendientes» `[PROPUESTA de texto]`, sólo con N > 0.
- **Errores a evitar.** Que 9 borre el vínculo: *avisa sin borrar* (`0012:136`). `lastfm.md:73,:290` dicen «limpiar estado dependiente», y eso está desfasado. Envío final al desvincular: descartado (D-293.11, y `lastfm.md:655` aún lo menciona). Un 4 como revocación sin medir. Colgar tablas de `lastfm_link`. Afirmar en documentos que revocar da 9 antes de M14.
- **Cómo se prueba.** Integración: 9 ⇒ `auth_error`, ningún envío más, pendientes intactos, otro usuario sigue enviando; revincular misma cuenta entrega; otra cuenta, 0 envíos y recuento correcto (mutación con rojo visto: **es el error 3 de §1**); desvincular con lote en vuelo no reinserta. **Bloqueado para darlo por bueno:** M14. Si la revocación diera 4, cambia la reacción de §2.3. Owner: revocar la app en Last.fm y ver la tarjeta.

---

## 4. Mediciones con una llamada real

### 4.1 Qué hay que medir

Todo sale de a §8, b §12 y c §11, limitado a lo que afecta a M22. Lo de M22b se queda en §8.

| Id | Pregunta | Qué se ve en su perfil público de Last.fm | Qué bloquea si no se mide |
|---|---|---|---|
| **M1** | POST de escritura por HTTPS. Forma JSON de un error y su código HTTP: `track.love` sin `track` (6), y con firma mala (13). Nombres de cabeceras (`Retry-After` u otras). Si `message` repite parámetros | **Nada** | §3.1 entero; registrar `message` |
| **M2** | `track.scrobble` **filtrado** con una pista: artista `Unknown Artist`, el ejemplo oficial de filtro (b §5.1). Forma de `ignored`, `ignoredMessage`, tipos | **Nada, si filtra.** Si no filtrara, una escucha de «Unknown Artist» | Parser de §3.1.4 |
| **M3** | Una pista aceptada, **sin `[i]`,** con no-ASCII y espacios (`Melora Prueba Ñandú`, `Canción de prueba 1`): firma y `+`. Forma: `@attr` o directo, objeto o array, números o cadenas, mayúsculas | **Una escucha, permanente** | §3.1.4, §3.4. Sin esto no se implementa el envío |
| **M4** | Una pista aceptada **con `[0]`**. ¿Mismo resultado que M3? | **Una escucha, permanente** | Parser; si se puede usar siempre `[i]` |
| **M5** | Lote de 3: aceptada, filtrada, aceptada, `timestamp` distintos. **Orden de las entradas, si `accepted + ignored` suma lo enviado, y si devuelve nuestro `timestamp`** | **Dos escuchas, permanentes** | Correspondencia por fila, §3.4.4 |
| **M6** | Lote de **11, todas `Unknown Artist`**, una con `album` y `albumArtist`. Sólo comprueba que no da 13 con `artist[10]` y `albumArtist[0]`. **Si M2 no filtró, M6 no se ejecuta:** serían 11 escuchas falsas | **Nada, si filtra** | Firma real de un lote; §3.1 |
| **M7** | Igual que M2 en XML, sin `format`: compara con M2 | **Nada** | Elegir entre JSON y XML (A7) |
| **M8** | `track.updateNowPlaying`. Forma de la respuesta. A ojo: cuánto dura en el perfil, y si un scrobble posterior lo quita | **«Scrobbling now» con la pista de prueba, un rato** | §3.5, sólo la forma: como no se reintenta ni se analiza, no bloquea la implementación |
| **M9** | `track.love` dos veces con la misma pista; leer `user.getLovedTracks` (sin autenticación) entre medias. ¿Error u `ok`? ¿Cambia la fecha? ¿Crea una pista desconocida? | **Un corazón en la pista de prueba, hasta M11** | Reintento de §3.6.5 |
| **M10** | `track.unlove` de una pista **nunca amada**: ¿error u `ok`? | **Nada** | §5 O1, y qué hacer si da error |
| **M11** | `track.unlove` de la pista de M9. Forma JSON | **El corazón desaparece** | §3.6 |
| **M12** | *Opcional, a decisión del owner:* reenviar **idéntica** la pista de M3. ¿Deduplica Last.fm? | **Posible escucha duplicada, permanente** | Nada: D-293.3 no depende de ello. Sólo afinaría el aviso de reintento |
| **M13** | Tras M22, sin guion: enviar de verdad sus 13 pistas reales. ¿Casan título y artista con Last.fm, o «Remastered» y `version_label` crean pistas nuevas? (inv §4) | Sus escuchas normales | Nada: revisa D-293.15 si sale mal |
| **M14** | **El último.** Con una `sk` obtenida antes: el owner revoca la aplicación en `last.fm/settings/applications`, y se llama a `track.unlove` de una pista de prueba no amada: si aún no hubiera efecto, tampoco cambia nada visible. ¿9, 4 u `ok`? | **Nada.** Hay que revincular después (~5 s, D-291) | **§3.9**, y la reacción de §2.3 a 9 y a 4 |
| **M15** | Opcional, a ojo: al autorizar, ¿la URL lleva `cb`? (a §3.2) | Nada | §5 O3 |

Lo que **no** se puede medir aquí y queda como desconocido: umbrales de 3, 4 y 5, cifra de 29, si Last.fm recibió algo en un `unconfirmed`, caducidad exacta de Now Playing.

### 4.2 Guion que ejecutaría el owner, como F0 de M20 `[PROPUESTA]`

**Antes de nada, y va en negrita también en la salida del guion: M3, M4, M5 y M12 escriben en su perfil público para siempre.** No hay método de API para borrar un scrobble `[OFICIAL, ausente; d §3]`; que la web permita borrarlo a mano es conocimiento general sin verificar aquí. Por eso nombres inconfundibles y `timestamp` de hace unos segundos.

**Cómo se monta** (una pieza de `server-engineer`, sólo después de que el orquestador lo apruebe):

1. **Script en un fichero,** copiado al contenedor y ejecutado allí: el owner usa PowerShell y no tiene `python` en el PATH. `docker compose cp <guion> api:/tmp/...` y `docker compose exec api python /tmp/... --pasos M1,M2`. Confirmar el nombre del servicio en la pieza. **Nunca `python -`**, y al terminar se borra el fichero.
2. **Sin leer la entrada estándar,** para que no se pueda quedar esperando (`.claude/rules/background-tasks.md`). Pasos por argumento, en secuencia, y se para en el primer resultado inesperado. `timeout` por petición, y el proceso entero con un límite. Un paso que escribe en el perfil exige además `--acepto-perfil-publico`.
3. **Credenciales.** Clave y secreto del entorno del contenedor (`MELORA_LASTFM_API_KEY`, `MELORA_LASTFM_SHARED_SECRET`, `0033:50`). Para la `sk`, dos caminos:
   - **Preferido: sesión propia del guion, sin tocar la base.** Hace `auth.getToken` y muestra la URL de autorización (es **la única salida con la clave de API y un token de un solo uso**, inevitable porque hay que abrirla, y va avisado), espera con `auth.getSession` hasta un tope, y mantiene la `sk` sólo en memoria del proceso. Autorizar otra vez en cada ejecución es poco trabajo. Sin lectura de la base ni excepción de reglas.
   - **Respaldo: leer el vínculo del owner** con el código existente (`link_service.py:358-361,:444-445`). **Para el orquestador:** es base `melora`, y `.claude/rules/server.md` pide `MELORA_DB_NAME=melora_ci` fuera de pytest, de modo que necesitaría excepción explícita: sólo `SELECT` de esa fila, con `MELORA_DB_NAME=melora` dicho a la vista. Sólo si el preferido no funciona.
4. **Sólo se imprimen formas:** por cada respuesta, código HTTP, nombres de claves, tipos, objeto o array, longitudes, recuentos, códigos de error e `ignoredMessage`, y los nombres de cabecera sin valores. Los nombres de pista de prueba **sí**, para ver el orden. **Nunca,** salvo la URL del punto 3: `sk`, secreto, `api_sig`, clave de API, URL con parámetros ni la petición. La pieza incluye una prueba de que la salida no contiene esas cadenas, con valores falsos.
5. **Sin registros adicionales ni ficheros de salida** salvo redirigir él mismo. El owner pega la salida; se guarda como *fixture* y va a la especificación, igual que F0.
6. **Orden:** M1 → M2 → M7 → M6 → M3 → M4 → M5 → M8 → M9 → M10 → M11, de menos a más visible. M12, si quiere. **M2 antes que M3** evita ensuciar el perfil por un defecto de firma.
7. **M14, ejecución aparte y la última,** porque obliga a revincular y deja inservible la sesión anterior `[INFERENCIA: revocar debería afectar a todas las de la aplicación]`. Como la `sk` en memoria no sobrevive entre ejecuciones: autoriza, el guion avisa «revoca ahora», espera un tiempo fijo y acotado (por ejemplo 2 minutos), hace **una** llamada e imprime sólo el código. Termina solo.
8. **Tiempo:** pocos minutos, una decena de peticiones, una a una: no se acerca a ningún ritmo que preocupe `[INFERENCIA]`.

**Lo que no se puede empezar sin estas mediciones:** §3.1.4 (parser) y §3.4 (envío) dependen de M1-M5; la reacción a 9 y 4 de §3.9 depende de M14. El resto, §3.2, §3.3, §3.5, §3.7, §3.8 y gran parte de §3.6, se pueden implementar antes.

---

## 5. Decisiones que faltan

### 5.1 Para el owner

Son preguntas, no cambian lo decidido. Las ordeno por lo que bloquean. La regla de Spotify se aplica sin resultado: el inventario sólo aporta conocimiento general sin verificar (inv §5), y no consta equivalente. **Toda recomendación aquí es solución propia.**

| # | Pregunta | Opciones | Recomendación y por qué |
|---|---|---|---|
| **O1** | **Unlike de un Me gusta anterior a vincular.** D-293.4 no lo envía al amar. Si luego lo quita, un `unlove` puede caer en una pista no amada (efecto sin documentar) o **borrar un love hecho por el usuario en Last.fm** (c §2.4) | A) No enviar `unlove` si el like es anterior a vincular. B) Enviarlo, y que Last.fm quede como Melora | **A.** Simétrico con D-293.4: lo que no se llevó, no se retira. Borrar algo que el usuario no ha tocado es peor que dejar un love de más, y éste se quita en Last.fm con un clic. Coste: hasta M22b, una pista puede seguir amada allí y no aquí; es lo mismo que ya aceptó D-293.1 |
| **O2** | **`albumArtist`.** Opcional, oficial *"if this differs from the track artist"*. D-293.15 sólo fija título, artista principal y álbum | A) No enviarlo en M22. B) Enviarlo cuando difiera, si el catálogo lo sabe | **A.** No hay dato fiable (`album_track` es N a N y puede estar vacío), y un opcional mal puesto es peor que ausente. Coste: los recopilatorios pueden agruparse peor en Last.fm. Revisable con M13 |
| **O3** | **`cb` y página de *callback*** (D-290 la dejó de respaldo). `cb` sólo está documentado para el flujo web y su mezcla con `token` en ninguna (a §3). No redirige `[MEDIDO]`, aunque D-290 no registró si la URL llevaba `cb` (a §3.2). La página dice sólo *«You can close this tab and go back to Melora.»* (`lastfm_callback.py:34`) y siempre es igual | A) Mantener tal como dejó D-290. B) Quitar `cb`, ruta y página: es código inerte y un punto público menos (`lastfm_client.py:125-129`) | **A en M22,** porque no le afecta, es lo que él ya decidió y hay que mantener alcance. **Anotar B en `improvements.md`** con M15 hecho, y si M15 confirma que no redirige con `cb`, quitarlo |
| **O4** | **Error 8 en `track.scrobble`.** `errorcodes` dice *"Please try again"*; `/api/scrobbling` dice no reintentar; no consta si se aplicó (a §6.3). `0012:188` lo reintenta | A) Tratarlo como `unconfirmed`, sin reenvío. B) Reintento automático con tope, como dice el ADR | **A.** Es el mismo razonamiento de D-293.3: mejor perder que duplicar, y la línea de la tarjeta le da el reintento a mano. Coste: una caída larga con 8 puede dejar muchos «sin confirmar». Love no cambia: ahí sí se reintenta |
| **O5** | **Ignorado por límite diario (código 5).** `0012:163` pausa al usuario y «reanuda sin descartar», pero D-293.16 pone lo ignorado sólo en registros y Last.fm no dice si conviene reintentar, ni qué es un día (b §6) | A) Terminal, como 1-4: sólo registro. B) Vuelve a `pending` y pausa hasta el día UTC siguiente, como el ADR | **B,** si M5 confirma correspondencia: es un rechazo por cupo, no por la pista, y descartar sería perder escuchas por un límite temporal. Es casi imposible que ocurra con reproducción normal `[INFERENCIA]`. Sin correspondencia, A |
| **O6** | **«Recently scrobbled» frente a lápidas.** D-293.6 purga a los 14 días y D-293.8 pide las últimas 3 entregadas. Sin escuchar 14 días, la sección desaparecería | A) La purga conserva las 3 últimas `accepted` por usuario. B) Aceptarlo: la sección se oculta | **A.** «Recientes» que se vacía porque te fuiste dos semanas es raro, y el coste son tres filas por usuario. Sólo una excepción a la purga |
| **O7** | **¿Cuánto dura «N descartados»?** D-293.5 lo pide «cuando hay algo que atender» y no ofrece acción | A) Hasta que caduquen las lápidas, 14 días. B) Con un botón de cerrar | **A.** Sin añadir controles a una desviación que ya se enseña |
| **O8** | **Imágenes (ToS 5.1.8).** *"You will not use any audio, audiovisual, images and/or artwork, whether or not accessible through the API"* (cita recortada, d §2.5). El repositorio contempla pintarlas por URL (`0012:357`, `lastfm.md:473,:488`). **No afecta a M22**, que usa carátulas de Melora; sí a M23. No es consejo legal: **que una persona abra la cláusula** antes de decidir (d §0) | A) No usar nunca imágenes de Last.fm y corregir los documentos. B) Dejarlo abierto para M23 | **A.** Se decide gratis ahora y no hay código afectado (`grep`, d C1). Si algún día hicieran falta, se pregunta a Last.fm (d §7) |

**A su atención, sin decisión pendiente** (d §2.5, d §2.1): ToS 5.1.8 y 4.7 hablan de asociación con uso no autorizado de contenido, y 3.1 limita a uso no comercial. Los informes no lo valoran y esta guía tampoco.

### 5.2 Para el arquitecto (ADR de M22)

| # | Decisión | Orientación |
|---|---|---|
| **A1** | Acceso a la `sk` y a `auth_error` del worker | GRANT por columnas en 0045 (§3.7). El worker ya tiene el llavero. Enmienda ADR-0033 |
| **A2** | Cuánto del gestor de `0012` §7 entra, y dónde vive | Lo mínimo de §3.2, estado en PostgreSQL. Worker para scrobbles y love; `api` para Now Playing, porque D-293.2 prohíbe la cola y el turno son 5 s. Decidir si el 29 para también lo interactivo |
| **A3** | Clave del outbox: `listen.id` o la de `0012:151` (C4) | `UNIQUE (listen_id)`: la idempotencia de ingesta ya la da `(user_id, client_listen_id)`, y una fusión no reabre nada. Comprobar si las lápidas siguen haciendo falta (`0012:183`), también por O6 |
| **A4** | Frontera de módulos: quién encola | Las rutas, como `listen_visibility`; `playback` y `library` no importan `lastfm` |
| **A5** | Mapa de errores y `_call` con `sk` | §2.3 y §3.1, incluyendo cómo expone «pudo llegar» y la sonda del 13 |
| **A6** | **Nuevo:** qué identifica un love para retirarlo | `liked_at >= linked_at`, sin más estado; o una tabla `(user_id, track_id, nombres enviados)`, que da además los nombres de §3.6.6 y es el estado anti-bucles que M22b necesitará (`0012:235-239`). Me inclino por la tabla |
| **A7** | **Nuevo:** JSON o XML en escritura | Decidir tras M7. JSON por coherencia, salvo que M1-M5 den algo inservible; XML es la única forma con ejemplo oficial |

---

## 6. Choques con los documentos existentes

**No se han editado.** Corrección propuesta para quien los enmiende. `lastfm.md` = `docs/specifications/integrations/lastfm.md`.

| Fichero:línea | Qué dice | Corrección propuesta | Base |
|---|---|---|---|
| `lastfm.md:41` | Ordenar «alfabéticamente» | Tabla ASCII en arrays; añadir UTF-8 y vector oficial | a §7.2 |
| `lastfm.md:56,:398` | Ninguna página oficial menciona HTTPS | Sí lo mencionan, sólo para móvil | a H10 |
| `lastfm.md:64,:84,:95,:97,:103,:106-108,:114` | Callback como camino principal; sin callback como *fallback* | En escritorio no redirige, y el «fallback» es el camino normal | D-290, a §7.2 |
| `lastfm.md:70` | «No caduca» | *"infinite lifetime by default"* | a §4 |
| `lastfm.md:71` | **[OFICIAL]** revocar devuelve 9 | Inferencia hasta M14 | a H5 |
| `lastfm.md:73,:290` | Limpiar estado dependiente | Avisar sin borrar, como `0012:136` | b §11.2 |
| `lastfm.md:113` | Cita de `webauth` no encontrada; `cb` [NO VERIFICADO] | Cita correcta; `cb` oficial sólo en web | a §7.2 |
| `lastfm.md:127` | `ignoredMessage` | Dos mayúsculas en páginas oficiales | b §5.1 |
| `lastfm.md:138-139` | «Deben», «parte del contrato» | *"recommended"*, *"should"* | b §11.2 |
| `lastfm.md:146-152` | Códigos 1-5 | Añadir el 0 y que puede haber nuevos | b §6 |
| `lastfm.md:160,:374` | Timeout PENDIENTE | Resuelto por D-293.3 | b §11.2 |
| `lastfm.md:184,:359` (R6) | Mitigar con `autocorrect`/`getCorrection` | En love no existe `autocorrect`; D-293.15 ignora correcciones | c C3 |
| `lastfm.md:196` | Lista «ordenada por fecha» | Orden no documentado (M22b) | c C1 |
| `lastfm.md:267,:572,:289` | 8 con *backoff* | Contradicción oficial; según O4 | a §6.3 |
| `lastfm.md:267,:571` | 29 con *backoff* bajo epígrafe [OFICIAL] | Marcar como decisión de Melora | b §11.2 |
| `lastfm.md:288` | 4: credenciales de instancia | Depende del método | a §7.4 |
| `lastfm.md:284-297` | Tabla «de /api/errorcodes» parcial | Remitir a la completa: falta 15 y los permanentes | a §7.2 |
| `lastfm.md:294` | Reintentar `getSession` ante 14 | Marcarlo como medido | a §7.2 |
| `lastfm.md:331-332` | Se guarda `subscriber` | El cliente no lo lee | a §7.1 |
| `lastfm.md:375` frente a `:543-545` | «1-2 req/s, 5 pico, concurrencia ≤ 4» y «1 req/s, 5 pico, concurrencia 2» | Una sola, marcada como presupuesto interno, no como límite | a §7.2, d §2.9 |
| `lastfm.md:473,:488`; `0012:357`; `0014:107` | Imágenes: no persistir, sí render por URL | Según O8 | d C1 |
| `lastfm.md:532,:565` | «No tolera pérdida», «Cola, nunca descarte» | Hay `unconfirmed` y ventana | D-293.3, D-293.6 |
| `lastfm.md:548` | Tiempos 10 y 30 s | El cliente usa 3 y 8 s (a revisar para lotes, §3.4) | a §7.1 |
| `lastfm.md:655` | «U ofrecer un envío final» | Se descartan | D-293.11 |
| `0012:71`, `:93`, `lastfm_client.py:134` | HTTPS y `format=json` sin medir | Actualizar tras M1 y M7 | b §11.2 |
| `0012:136` | Error 9 ⇒ `auth_error` | Mantener, marcado inferencia hasta M14 | a H5 |
| `0012:142-146` | Tiempo acumulado bajo [VERIFICADO-DOC] | «played» no se define: lectura de Melora | b §1 |
| `0012:151` | Clave `(user_id, identidad, timestamp)` | Según A3 | C4 |
| `0012:153` | «FIFO estricto» [VERIFICADO-DOC] | *"should"*; decir por qué columna | b §11.2 |
| `0012:155,:152` | Estado por pista desde la respuesta | Depende de M5 | b §5.3 |
| `0012:158`, `:507`, `:512` | Timeout y valores pendientes del owner | Resueltos, D-293.3 y D-293.6 | b §11.2 |
| `0012:161,:199` | Reintento y recuentos «en Ajustes», «por cada motivo» | En la tarjeta, «N sin confirmar», «N descartados» | D-293.5 |
| `0012:163` | 1-4 «se exponen agregados en Ajustes» | Sólo registros | D-293.16 |
| `0012:163` | 5 pausa y reanuda | Según O5; «día» sin definir | b §6 |
| `0012:188,:309` | 8 transitorio | Según O4 | a §6.3 |
| `0012:190` | Revincular entrega lo pendiente | Sólo con la misma cuenta | D-293.7 |
| `0012:203` | `autocorrect` en love; normalizar desde identidad canónica | Sin `autocorrect`; título visible y artista principal | c C2, c C9, D-293.15 |
| `0012:306-314` | Reacciones por código | Añadir 2, 3, 5, 6, 7, 27; 4 por método; 13 con sonda | a §7, d C11 |
| `0012:311` | 13: bug propio, se alerta | Según A5: sonda para distinguir fila de secreto | §2.3 |
| `0012:312` | 4 es de instancia | Con `sk`, sin resolver hasta M14 | a §7.4 |
| `0012:395` | Aviso y envío final al desvincular | Sólo recuento y descartar | D-293.11 |
| `0014:107` | Sólo prohíbe persistir imágenes | Según O8 | d C1 |
| `0022:46-51` | Sólo se emite al cualificar | Añadir aviso de inicio, sólo Now Playing | D-293.2 |
| `0022:77-79` | Los eventos crudos no los necesita nada de M22 | Falso para Now Playing. La fila de escucha no cambia: el aviso **no** es un evento crudo y no se guarda | C1, D-293.2 |
| `0033:18`, `:22` | Flujo híbrido con `cb`; `cb` oficial | `cb` sólo en web; no redirige | D-290, a §7.3 |
| `0033:23` | «Error 9 ⇒ `auth_error`» entre lo que no cambia | Marcar inferencia hasta M14 | a H5 |
| `0033:134` | `auth_error` en M22/M23 | Sigue; ahora con permiso del worker | A1 |
| `0033:187`, `:193` | Redirige con `GET`, IP de LAN válida | No medido en este flujo; según O3 | a §7.3 |
| `0033:203` | Del gestor, sólo un tope; el resto de M22/M23 | Según A2 | A2 |
| `MIG:0044_lastfm_link.py:155-159` (**no se edita**, inmutable) | El worker no lee `sk` ni hace `UPDATE` | Lo dice la 0045 | C2 |
| `lastfm_client.py:4` | «Sólo auth» | Actualizar al tocarlo (código, no documento) | inv §7 |

---

## 7. Orden de implementación propuesto

Una pieza por encargo (`.claude/rules/agent-boundaries.md`): implementar y unitarias en un encargo; **integración en otro, después**. Cada pieza que mute código pide revertir la mutación antes de informar. Con los hechos de esta guía copiados en el encargo, no «lee estos cuatro documentos».

**Fase A: antes de cualquier código de producto**

| # | Pieza | Quién | Depende de |
|---|---|---|---|
| A-1 | Respuestas a §5.1 | Owner | — |
| A-2 | Guion de §4.2 | `server-engineer` | — |
| A-3 | Ejecutar M1-M11, pegar salida | Owner | A-2 |
| A-4 | ADR de M22 (A1-A7, enmiendas §6) y especificación con contrato de cliente, a partir de la forma medida | `system-architect` | A-1, A-3 |

A-4 puede ir sin M14; esa medición se hace al final porque obliga a revincular.

**Fase B: servidor, de una en una.** Dos agentes del mismo lado no se solapan.

| # | Pieza | Depende de | Componente |
|---|---|---|---|
| S1 | **Deuda de M21:** `User-Agent`, categorías de error, mapa por método. Sin métodos nuevos. Pruebas M21 verdes. No necesita mediciones ni ADR nuevo: se puede hacer ya, en secuencia con A-2 | — | §3.1.1-2 |
| S2 | Firma: vectores de prueba. `_call` con `sk`, «pudo llegar», cuatro métodos, parser desde *fixture* | S1, A-4 | §3.1.3-6 |
| S3 | Migración 0045: tablas, GRANT, `USER_SCOPED_TABLES`, `TRUNCATE`. **Batería entera** | A-4 | §3.7 |
| S4 | Limitador, disyuntor y parada | S2, S3 | §3.2 |
| S5 | Encolar en la ingesta | S3 | §3.3 |
| S6 | Envío por lotes: turno, transiciones, recuperación de `sending` | S2, S4, S5 | §3.4 |
| S7 | Purga y retención | S6 | §3.4.7 |
| S8 | 9 ⇒ `auth_error`; revincular, comparar cuenta y descartar | S6 | §3.9.1-2 |
| S9 | Desvincular, borrar usuario, lote en vuelo | S5 | §3.9.3-4 |
| S10 | Endpoint Now Playing | S2, S4 | §3.5.2-4 |
| S11 | Cola de love y su envío | S4 | §3.6 |
| S12 | Lectura de recuentos, últimas 3, reintento manual, recuento para la hoja | S6, S9 | §3.8.1 |

Tras S3, S5, S6, S8, S9, S11: una pieza de `test-verifier` de integración, que **no** se solapa con otras del servidor, porque usa `melora_ci`.

**Fase C: cliente, de una en una, puede solaparse con B** (excepción de `model-policy.md` regla 7): sólo tras A-4, y cada una contra el contrato.

| # | Pieza | Depende de |
|---|---|---|
| C1 | Aviso de Now Playing desde el acumulador, con pruebas | A-4; contra S10 para probar real |
| C2 | Ventajas y subtítulo | A-4 |
| C3 | Línea de estado y diálogo de reintento | Contrato de S12 |
| C4 | «Recently scrobbled» | Contrato de S12 |
| C5 | Recuento en la hoja de desvincular | Contrato de S12 |

Leer `ui-feedback-guide.md` en C3, C4 y C5. **Sólo con una pieza por encargo, no «C3 y C4».**

**Fase D: cierre** (`.claude/rules/milestone-gates.md`)

1. Reconstruir imagen de api y worker, que no recoge commits.
2. `code-reviewer` y `security-auditor`, en paralelo, sobre el diff entero. Foco: `sk` en registros, las transiciones hacia `pending`, fuga de lo privado, permisos de 0045.
3. Sólo entonces paquete de prueba del owner: M14, M13, revocar, revincular misma cuenta y otra, enseñar la desviación de D-293.5.
4. Lo escrito tras su prueba, de nuevo a revisión y auditoría, antes del APROBADO.
5. `improvements.md`: interruptor (D-293.14) y O3.

---

## 8. Fuera de M22

### M22b: Last.fm → Melora (D-293.1, D-44)

**No se construye:** sondeo, diff, importación, Needs your pick, `pending_resolution`, tope de YouTube Music.

**Hay que conservar, sin construir nada:**
- Tablas por `user_id`, no colgadas de `lastfm_link`.
- Los nombres enviados en un love (A6), porque el estado anti-bucles de `0012:235-239` los necesita, y el love no devuelve eco (c C4).
- «in sync» sigue en «Coming soon»: el sentido de vuelta no existe todavía.
- Lo aprendido, para que nadie lo redescubra: `user.getLovedTracks` no promete orden, total ni instantánea estable (c §3, §9). El incremental `uts <= último` es una suposición (c C1). «Gana el más reciente» no se puede aplicar a un unlove, porque no tiene fecha (c C5). Una pasada completa puede omitir una pista viva si alguien desama durante ella, y la mitigación es confirmar con `track.getInfo` (c §9). `limit` máximo, campo de loved y `@attr` son a medir (c §11). Tensión de retención con ToS 4.3.4 (d C4).

### M23: recomendaciones y mixes

**No se construye:** lecturas `user.get*`, `artist.getSimilar`, las clases P3-P5 del gestor.

**A conservar:**
- `chosenByUser`: no se envía (D-293.10); la guía dice `"false"` y el método `1`/`0` (b §7), y un mix es *"some other recommendation service"*. Se revisa en M23.
- `match` de `track.getSimilar` sin rango documentado, ejemplo 10.95; `0014:301,:347` asume 0-1 (d C2).
- `artist.getTopTags` sin `count` (d C6). Tope de 100 MB y lectura de 4.3.4 (d C3). Enlaces y `url` (d C5). Sin estrategia para `chart.*` y `geo.*` (d C10).
- Lo que el limitador deje hecho no debe impedir añadir clases; no hace falta añadirlas ahora.

### Sin dueño en estos milestones

Preguntas que sólo puede responder Last.fm (d §7): botón frente a crédito textual, tope por clave, uso multiusuario, ToS 5.1.6 con el nombre de usuario.

### Fuentes

Oficiales, leídas el 2026-10-30 de forma indirecta (§0):
[/api](https://www.last.fm/api) · [intro](https://www.last.fm/api/intro) · [rest](https://www.last.fm/api/rest) · [errorcodes](https://www.last.fm/api/errorcodes) · [authspec](https://www.last.fm/api/authspec) · [desktopauth](https://www.last.fm/api/desktopauth) · [webauth](https://www.last.fm/api/webauth) · [scrobbling](https://www.last.fm/api/scrobbling) · [track.scrobble](https://www.last.fm/api/show/track.scrobble) · [track.updateNowPlaying](https://www.last.fm/api/show/track.updateNowPlaying) · [track.love](https://www.last.fm/api/show/track.love) · [track.unlove](https://www.last.fm/api/show/track.unlove) · [track.getInfo](https://www.last.fm/api/show/track.getInfo) · [user.getLovedTracks](https://www.last.fm/api/show/user.getLovedTracks) · [user.getRecentTracks](https://www.last.fm/api/show/user.getRecentTracks) · [submissions, retirado](https://www.last.fm/api/submissions) · [ToS de la API](https://www.last.fm/api/tos) · [términos del sitio](https://www.last.fm/legal/terms) · [privacidad](https://www.last.fm/legal/privacy).

Terceros, no equivalen a oficial: [pylast](https://github.com/pylast/pylast/blob/main/src/pylast/__init__.py) · [Navidrome, responses.go](https://github.com/navidrome/navidrome/blob/master/adapters/lastfm/responses.go) · [ferrous, PR 137](https://github.com/Tiaxi/ferrous/pull/137) · [scrobble-backfill, PR 102](https://github.com/wesback/scrobble-backfill/pull/102) · [foro: backfill y 14 días](https://support.last.fm/t/backfill-via-api-not-appearing-scrobbles-accepted-but-not-visible/116523) · [foro: límite](https://support.last.fm/t/rate-limit-exceeded/112980) · [foro: perfiles privados](https://support.last.fm/t/private-profiles/2050).

No leídas: `/api/accounts`, `/api/account/create` (requieren sesión); diagrama de `/api/scrobbling` (imagen, a §8).
