# Last.fm — especificación de integración

> **Fecha de verificación: 2026-09-12.** Verificado por `integration-researcher` contra documentación oficial de Last.fm.

> **Revisión 2026-09-12.** Corregidas tres contradicciones con decisiones vinculantes del owner, detectadas al redactar ADR-0014: (1) este documento proponía conservar una ruta de recomendaciones **solo con señales locales**, que **D-14 prohíbe expresamente**; (2) proponía un presupuesto de caché de 80/100 MB, **sustituido por D-64** (objetivo interno de 50 MB por instancia); (3) varios puntos marcados como PENDIENTE ya están resueltos por D-49, D-63 y D-64. Manda siempre `open-questions.md` §0.
> **Reverificación bloqueante del owner: 2026-09-12 — ver §11.** Sin §11 no se escribe ADR-0012.
> Decisiones vinculantes relacionadas: D-13, D-14, D-15, D-24, D-42, D-43, D-44, D-50, D-51.
> Esta especificación **no** implementa nada. No se usaron credenciales reales ni se autenticó ninguna cuenta.

## 0. Clasificación de la evidencia

| Marca | Significado |
|---|---|
| **[OFICIAL]** / **[VERIFICADO-DOC]** | Documentado en `last.fm/api/*`, consultado el 2026-09-12 (URL citada). Es un hecho contractual/documental. |
| **[OBSERVADO]** | Comportamiento comprobado empíricamente el 2026-09-12 con peticiones **sin credenciales**. Es real, pero **no está garantizado por escrito** y puede cambiar sin aviso. |
| **[SUPOSICIÓN]** | Razonamiento de Melora sobre hechos verificados. No es un hecho de Last.fm. Debe revisarse si cambia el contexto. |
| **[NO VERIFICADO]** | No aparece en la documentación oficial consultada ni se pudo comprobar. No debe implementarse como si fuera un hecho, ni rellenarse con suposiciones. |

Fuentes oficiales consultadas el 2026-09-12:
`https://www.last.fm/api/authentication`, `/api/desktopauth`, `/api/webauth`, `/api/authspec`, `/api/scrobbling`,
`/api/intro`, `/api/tos`, `/api/errorcodes`, `/api` (índice de métodos),
`/api/show/{auth.getSession, track.scrobble, track.updateNowPlaying, track.love, track.unlove, user.getLovedTracks, user.getRecentTracks, user.getTopArtists, user.getTopTracks, user.getTopTags, user.getInfo, artist.getSimilar, artist.getTopTracks, artist.getTopTags, track.getSimilar, tag.getTopTracks, album.getInfo}`.

Fuentes adicionales de la reverificación del 2026-09-12 (§11): `https://www.last.fm/resources` (404), `https://www.last.fm/about/trackmymusic`, `https://github.com/lastfm/liblastfm`, y sondas HTTPS sin credenciales contra `https://ws.audioscrobbler.com/`.

---

## 1. Veredicto sobre el protocolo (responde a D-42)

**Last.fm NO usa OAuth 2.0.** Usa un protocolo propietario basado en:

- **API key** (32 caracteres) + **shared secret**, obtenidos registrando una aplicación en la página de cuentas de API. **[OFICIAL]** `/api/authentication`
- Un **token de autorización** de un solo uso.
- Una **session key (`sk`)** por usuario.
- Una **firma `api_sig`** calculada con **MD5** sobre los parámetros y el shared secret.

No hay: access token, refresh token, `scope`, `state`, PKCE, ni `Authorization: Bearer`. Cualquier diseño que asuma OAuth 2.0 es incorrecto.

### 1.1 Construcción de `api_sig` **[OFICIAL]** `/api/authspec`

1. Ordenar **todos** los parámetros alfabéticamente por nombre. En arrays manda el orden de tabla ASCII (*"artist[10] comes before artist[1]"*, `track.scrobble`); los parámetros van en UTF-8; vector oficial: `md5("api_keyxxxxxxxxxxmethodauth.getSessiontokenyyyyyyilovecher")`. Medido con arrays, mayúsculas y no-ASCII: M3, M6 (enmienda ADR-0034 / M3, M6, 2026-10-30).
2. Concatenarlos como `<nombre><valor>` sin separadores.
3. **Excluir `format` y `callback`** de la firma.
4. Añadir al final el **shared secret**.
5. Calcular el **MD5** de la cadena resultante.

La doc oficial ilustra la cadena de entrada con la forma `api_key<key>methodauth.getSessiontoken<token><secret>`.

> MD5 es obligatorio por protocolo; no es una elección de Melora. El valor de seguridad recae por completo en mantener secreto el shared secret. Documentar esto en el ADR para que no se confunda con una debilidad introducida por nosotros.

### 1.2 Endpoint base y transporte

- Raíz de la API documentada: `http://ws.audioscrobbler.com/2.0/` **[OFICIAL]** `/api/intro`.
- Respuestas en XML por defecto; JSON disponible vía `format=json` **[OFICIAL]** `/api/intro`.
- Se exige una cabecera **User-Agent identificable** en todas las peticiones **[OFICIAL]** `/api/intro`.
- **HTTPS: `https://ws.audioscrobbler.com/2.0/` responde correctamente sobre TLS [OBSERVADO 2026-09-12], pero Last.fm NO lo documenta en ninguna página oficial [NO VERIFICADO].** Corrección: las páginas oficiales mencionan HTTPS sólo para móvil; POST de escritura por HTTPS medido en M1 (enmienda ADR-0034 / M1, 2026-10-30).
  Evidencia completa, metodología y consecuencias de diseño en **§11.1**. Regla operativa: **usar siempre `https://` y fallar cerrado**; nunca degradar a `http://` ni desactivar la verificación de certificado.

### 1.3 Los tres flujos que existen **[OFICIAL]**

| Flujo | Mecanismo | ¿Sirve para Melora? |
|---|---|---|
| **Web** (`/api/webauth`) | Navegador a `http://www.last.fm/api/auth/?api_key=X` (con `cb` opcional) → Last.fm redirige al callback añadiendo `token=…` → `auth.getSession` | **Sí** |
| **Desktop** (`/api/desktopauth`) | `auth.getToken` (firmado) → navegador a `…/api/auth/?api_key=X&token=Y` → usuario autoriza → `auth.getSession` | **Sí, y es el camino normal de Melora:** no redirige; el usuario vuelve a la app (enmienda ADR-0034 / D-290, 2026-10-30) |
| **Mobile** (`auth.getMobileSession`) | La app envía **usuario y contraseña de Last.fm** por POST HTTPS | **Prohibido.** Obligaría al usuario a entregar su contraseña de Last.fm a MeloraServer. Incompatible con las reglas de seguridad del proyecto. |

### 1.4 Ciclos de vida **[OFICIAL]**

- **Token de autorización:** válido **60 minutos**, **de un solo uso**; se consume al crear la sesión (`/api/desktopauth`, `/api/webauth`).
- **Session key:** *"Session keys have an infinite lifetime by default"* (`/api/desktopauth`, `/api/authspec`). **«Por defecto», sin otra caducidad documentada; no se refresca** (enmienda ADR-0034 / §9, 2026-10-30).
- La `sk` **sí puede ser revocada por el usuario** desde sus ajustes de Last.fm. Que revocar invalide la `sk` y que el **error 9 — "Invalid session key - Please re-authenticate"** (`/api/errorcodes`) pida reautenticar es oficial; que lo uno produzca lo otro es `[INFERENCIA]` hasta M14 (enmienda ADR-0034 / §6, 2026-10-30).

**Consecuencia para la arquitectura:** no existe maquinaria de refresh. El único evento de ciclo de vida es la revocación, que se detecta *a posteriori* por el error 9. MeloraServer trata el error 9 como `auth_error`: **avisa sin borrar datos**, como ADR-0012 §3, y muestra "Vincular Last.fm"; el borrado sólo ocurre al desvincular (enmienda ADR-0034 / §6, 2026-10-30).

---

## 2. Flujo aplicable a Melora (viabilidad de D-42)

**Veredicto: D-42 es viable tal y como está redactada, con dos matices que exigen decisión.**

Lo que D-42 exige y el protocolo **sí** permite:
- Credenciales de aplicación guardadas en el servidor y **nunca enviadas al cliente**: correcto, la `api_sig` se calcula en el servidor y el shared secret nunca necesita salir de ahí. **[OFICIAL]**
- Abrir el navegador del sistema para que el usuario autorice: es exactamente el flujo desktop/web. **[OFICIAL]**
- Recibir un callback en MeloraServer: soportado por el flujo web mediante `cb` y/o el callback configurado en la cuenta de API. **[OFICIAL]** `/api/webauth`. En el flujo de escritorio que usa Melora Last.fm no redirige: el callback queda de respaldo (enmienda ADR-0034 / D-290, 2026-10-30).
- Sesión personal cifrada por usuario en el servidor: el protocolo entrega una `sk` por usuario, apta para eso.

### 2.1 Flujo recomendado (híbrido, resuelve el punto de seguridad de §0.1)

```
1. Cliente: "Vincular Last.fm"  ->  MeloraServer
2. MeloraServer: auth.getToken (firmado)  ->  recibe `token`
3. MeloraServer persiste  (token -> user_id, created_at, estado=pendiente)   [vínculo del lado servidor]
4. MeloraServer devuelve al cliente la URL de autorización
5. Cliente abre el navegador del sistema en:
   https://www.last.fm/api/auth/?api_key=<key>&token=<token>[&cb=<callback de MeloraServer>]
6. Usuario autoriza en Last.fm
7. Callback en MeloraServer (solo trae `token`)  ->  se busca el token en la tabla del paso 3
8. MeloraServer: auth.getSession(api_key, token, api_sig)  ->  { name, key, subscriber }
9. Se cifra y guarda la `sk` + `name` para ese user_id; se marca vinculado
10. El cliente consulta/recibe el nuevo estado  ->  D-15 (invalidación reactiva)
```

**Medido en M21:** en este flujo Last.fm no redirige, aun con la *Callback URL* puesta en la cuenta de API, así que el paso 7 no ocurre en el camino normal; la vinculación entra por el sondeo y por la confirmación al volver a la app. El callback se mantiene como respaldo (D-294.3) (enmienda ADR-0034 / D-290, 2026-10-30).

**Por qué este híbrido y no el flujo web puro:** Last.fm **solo devuelve `token` al callback**; **no existe un parámetro `state` propio del protocolo [OFICIAL, por ausencia en `/api/webauth`]**. Generando el token nosotros en el paso 2, el vínculo `token → user_id` vive en la base de datos de MeloraServer y el callback no necesita transportar ningún dato de confianza. Esto satisface el requisito de `open-questions.md §0.1` ("atarse al usuario que inició el flujo… nunca aceptar una vinculación arbitraria") **sin depender de comportamiento no verificado**.

Reglas de seguridad obligatorias del callback:
- El endpoint público solo acepta un `token` que exista en la tabla de pendientes, no consumido y no caducado (< 60 min).
- El token se marca consumido de forma atómica (un solo uso, igual que en Last.fm).
- Un `token` desconocido ⇒ respuesta genérica de error; nunca crea una vinculación.
- Rate limiting, como el resto de endpoints públicos (coherente con D-23/D-25).

### 2.2 Matices que exigen decisión del owner

1. **El callback se configura en la cuenta de API de Last.fm** *("The callback URL must be configured in your API Account")* **[OFICIAL]** `/api/webauth`, con posibilidad de indicar otro por petición vía `cb`. **Que Last.fm acepte un `cb` arbitrario distinto del registrado, o que preserve los query params que se le pasen en `cb`, es [NO VERIFICADO].** Melora es self-hosted y cada instancia tiene una URL distinta (incluso `http://` en LAN, D-48). El diseño de §2.1 tolera esto porque no necesita datos en el `cb`, pero **la URL de callback sigue teniendo que ser registrable por el admin de cada instancia**. **Corrección:** esa cita no se encuentra hoy en `/api/webauth`, que dice *"You will also need to set up a callback url…"*; `cb` es oficial, sólo en el flujo web; en el de escritorio no hay redirección (enmienda ADR-0034 / D-290, 2026-10-30).
2. **Si no hay callback disponible, el protocolo sigue funcionando.** En el flujo desktop *"once the user has granted your application permission… the browser-based process is over"* y el usuario cierra el navegador **[OFICIAL]** `/api/desktopauth`. MeloraServer puede completar la vinculación llamando a `auth.getSession` **sin recibir ningún callback** (sondeo o acción explícita "Ya he autorizado"). Se escribió como *fallback* para instancias en LAN o sin URL pública estable; **superado: es el camino normal**, también con URL pública (enmienda ADR-0034 / D-290, 2026-10-30).

---

## 3. Scrobbling (D-43)

### 3.1 Endpoint **[OFICIAL]** `/api/show/track.scrobble`

- Método `track.scrobble`. **Es un servicio de escritura y debe llamarse por HTTP POST**, con todos los parámetros en el cuerpo, incluido `method`.
- Requiere `api_key`, `api_sig`, `sk`.
- **Obligatorios por pista:** `artist[i]`, `track[i]`, `timestamp[i]` (UNIX, UTC).
- **Opcionales por pista:** `album[i]`, `albumArtist[i]`, `duration[i]`, `trackNumber[i]`, `mbid[i]`, `streamId[i]`, `context[i]`, `chosenByUser[i]`.
- **Lote máximo: 50 scrobbles por petición** (`0<=i<=49`). Un scrobble único puede omitir la notación de array.
- Respuesta: `<scrobbles accepted="N" ignored="M">` y, por pista, `ignoredMessage code="X"` más atributos `corrected`. La guía oficial escribe `ignoredmessage`; método y Now Playing, `ignoredMessage`, que es lo medido. Forma JSON medida (M2, M3, M5, M6): `scrobble` objeto con una pista y array con varias; `corrected` y `code` cadenas; `#text` ausente o vacío; `@attr.accepted` e `ignored` números; el orden de la respuesta no es el enviado (enmienda ADR-0034 / M2, M5, 2026-10-30).

### 3.2 Reglas oficiales de cuándo cuenta como scrobble **[OFICIAL]** `/api/scrobbling`

1. *"The track must be longer than 30 seconds"*.
2. *"…has been played for at least half its duration, or for 4 minutes (whichever occurs earlier)"*.

Cumplidas ambas, el scrobble puede enviarse en cualquier momento (normalmente al terminar la reproducción). **Esto confirma D-43: "el servidor decide" es implementable con una regla oficial, no heurística.** MeloraServer necesita del cliente, como mínimo: identidad de pista, duración real y tiempo efectivamente reproducido (no solo posición final, para no contar seeks como escucha).

### 3.3 Scrobbles en diferido y cola **[OFICIAL]** `/api/scrobbling`

- Se recomienda (*recommended*) guardar los scrobbles pendientes en una caché local que **sobreviva a reinicios** (*should*) (enmienda ADR-0034 / §5, 2026-10-30).
- **Deberían enviarse en orden** (*should*, no obligación; mantenerlo es decisión de Melora, ADR-0034 §5): los cacheados antes que los nuevos (enmienda ADR-0034 / §5, 2026-10-30).
- Un lote admite hasta 50.

Esto encaja con la "cola de reintentos con backoff" de D-43, pero añade una restricción que D-43 no menciona: **el orden importa**. El outbox debe ser FIFO por usuario, no un conjunto de reintentos independientes.

### 3.4 Códigos `ignoredMessage` **[OFICIAL]**

| Código | Significado |
|---|---|
| 0 | Ninguno: aceptada (enmienda ADR-0034 / M3, 2026-10-30) |
| 1 | Artist was ignored |
| 2 | Track was ignored |
| 3 | Timestamp was too old |
| 4 | Timestamp was too new |
| 5 | **Daily scrobble limit exceeded** |

Puede haber códigos nuevos (*"We may add additional ignored codes"*): uno desconocido es ignorada, sin romper (enmienda ADR-0034 / §8, 2026-10-30).

**Los umbrales de "too old"/"too new" y el valor del límite diario NO están documentados: [NO VERIFICADO].** Son un riesgo directo para cualquier importación masiva o backfill histórico.

### 3.5 Idempotencia — conflicto con D-43

**D-43 exige que el sistema sea idempotente. El protocolo de Last.fm no ofrece ningún mecanismo de idempotencia: no hay clave de idempotencia, ni identificador de scrobble devuelto, ni endpoint de consulta de un scrobble concreto. [OFICIAL, por ausencia]. Que Last.fm deduplique internamente scrobbles idénticos con el mismo `(artist, track, timestamp)` es [NO VERIFICADO].**

No es un bloqueo de D-43, pero sí una obligación de implementación que debe quedar escrita en el ADR: **la idempotencia es responsabilidad exclusiva de MeloraServer**. Diseño mínimo: outbox persistente con clave única `(user_id, identidad_canónica, timestamp)`, transición de estado explícita (`pendiente → enviado → confirmado/ignorado`) y confirmación basada en los contadores `accepted`/`ignored` de la respuesta. Un reintento tras un timeout de red sin respuesta **puede** duplicar; hay que decidir si se prefiere arriesgar duplicado o pérdida (recomendación: no reenviar un scrobble cuya petición pudo llegar, salvo que se acepte el duplicado). **Resuelto por D-293.3:** no se reenvía; `unconfirmed`, con reintento a mano. La clave y la asignación de estados pasan a `UNIQUE (listen_id)` y correspondencia por `timestamp` (enmienda ADR-0034 / D-293.3, §3, §5, 2026-10-30).

---

## 4. Now Playing

- Método `track.updateNowPlaying`, **escritura, POST**, requiere `api_key`, `api_sig`, `sk`. **[OFICIAL]**
- Obligatorios: `artist`, `track`. Opcionales: `album`, `trackNumber`, `context`, `mbid`, `duration`, `albumArtist`. **[OFICIAL]**
- Debe enviarse *"as soon as a user starts listening to a track"*; es **opcional pero recomendado**; y **los fallos NO deben reintentarse**. **[OFICIAL]** `/api/scrobbling`
- **La caducidad del estado "now playing" NO está documentada: [NO VERIFICADO].** No implementar un refresco periódico basado en una suposición; enviar en cada cambio de pista.
- Advertencia oficial: **no usar las correcciones devueltas por el servicio de now playing como entrada del scrobble**, salvo que el usuario las haya aprobado explícitamente. **[OFICIAL]** `/api/show/track.scrobble`

---

## 5. Loved tracks y sincronización bidireccional (D-44)

### 5.1 Operaciones **[OFICIAL]**

| Operación | Método | Auth | Notas |
|---|---|---|---|
| Amar | `track.love` | `sk` + `api_sig`, **POST** | Params: `track`, `artist` |
| Desamar | `track.unlove` | `sk` + `api_sig`, **POST** | Params: `track`, `artist` |
| Leer | `user.getLovedTracks` | **No requiere autenticación**, solo `api_key` + `user` | `limit` (por defecto 50), `page`. Devuelve la fecha de "amado" (timestamp Unix + fecha formateada) |

Nota importante: `track.love` / `track.unlove` se direccionan **por nombre de artista y de pista**, no por un identificador. No existe un ID de Last.fm que podamos guardar para operar de forma inequívoca. Esto acopla la sincronización a la normalización de cadenas, y es una fuente estructural de desajustes. `track.love` no tiene `autocorrect`, y en M22 las correcciones de Last.fm se ignoran (enmienda ADR-0034 / D-293.15, 2026-10-30).

**El `limit` máximo de `user.getLovedTracks` no está documentado: [NO VERIFICADO]** (solo consta "defaults to 50"). El coste de una sincronización completa depende de ese valor.

### 5.2 ¿Se pueden detectar cambios? — respuesta directa a D-44

**No existe ningún mecanismo push ni de delta. La única vía es el sondeo (polling). [OFICIAL, por ausencia: no hay webhooks en la API y `user.getLovedTracks` no acepta ningún parámetro `from`/`since`/`after`].**

Detalle, que es lo que decide la viabilidad de D-44:

| Cambio en Last.fm | ¿Detectable? | Cómo | Coste |
|---|---|---|---|
| **Nuevo love** | Sí, de forma barata | La lista viene ordenada por fecha de amado (orden **no documentado**, a comprobar en M22b) (enmienda ADR-0034 / §9, 2026-10-30) y cada entrada trae su timestamp: leer página 1 y parar cuando `uts <= último_visto` | 1 petición en el caso normal |
| **Unlove** | **Solo por diferencia de conjuntos** | Paginar la lista **completa** y comparar con el último estado conocido | N peticiones por usuario y por pasada |

**Conclusión: D-44 (sincronización bidireccional) es técnicamente viable, pero la detección de *unloves* originados en Last.fm obliga a una resincronización completa periódica por usuario.** No es un bloqueo, pero sí una corrección de expectativas: "los cambios detectados en Last.fm se reflejan en Melora" no puede ser en tiempo real ni barato para las eliminaciones.

Recomendación para el ADR: dos ritmos distintos.
- **Incremental (frecuente):** solo página 1, detecta loves nuevos.
- **Completo (infrecuente, p. ej. diario o bajo demanda del usuario):** paginación completa, detecta unloves.
Ambos con la caché de estado sincronizado y el anti-bucle que ya exige D-44.

Señal complementaria: `user.getRecentTracks` con `extended=1` incluye *"whether or not the user has loved each track"* **[OFICIAL]**, pero solo para pistas scrobbleadas y con `limit` máximo 200 por página. Sirve como refuerzo, no como sustituto.

---

## 6. Señales para recomendaciones y mixes (D-13, D-14)

### 6.1 Hallazgo crítico: Last.fm **no** ofrece recomendaciones personalizadas por API

**`user.getRecommendedArtists` no existe en la API pública actual: la URL `https://www.last.fm/api/show/user.getRecommendedArtists` devolvió HTTP 404 el 2026-09-12, y el método no aparece en el índice oficial de métodos (`/api`). [OFICIAL]**

El índice completo de métodos `user.*` verificado el 2026-09-12 es: `getFriends`, `getInfo`, `getLovedTracks`, `getPersonalTags`, `getRecentTracks`, `getTopAlbums`, `getTopArtists`, `getTopTags`, `getTopTracks`, `getWeeklyAlbumChart`, `getWeeklyArtistChart`, `getWeeklyChartList`, `getWeeklyTrackChart`. **Ninguno devuelve recomendaciones.**

**Consecuencia para D-13/D-14:** Last.fm aporta **señales de gusto y un grafo de similitud**, no mixes ya hechos. Toda la inteligencia de recomendación es de Melora. D-13 ya lo describe así ("el Recommendation Engine selecciona…"), de modo que **no hay contradicción**, pero sí conviene que el owner lo tenga explícito: vincular Last.fm no "trae recomendaciones", habilita las materias primas para que Melora las calcule.

### 6.2 Señales verificadas y su granularidad **[OFICIAL, todas]**

| Señal (D-13) | Método | Granularidad y parámetros | Auth |
|---|---|---|---|
| Artistas favoritos | `user.getTopArtists` | `period` = `overall\|7day\|1month\|3month\|6month\|12month`; `limit` (def. 50), `page`. Devuelve rank, nombre, **playcount**, mbid, url, imágenes | No |
| Pistas favoritas | `user.getTopTracks` | Mismos `period`/`limit`/`page`; devuelve playcount, mbid | No |
| Álbumes favoritos | `user.getTopAlbums` | Idem | No |
| Loved tracks | `user.getLovedTracks` | `limit`, `page`, fecha de amado | No |
| Historial / scrobbles | `user.getRecentTracks` | **`from` y `to` (timestamps UNIX)**, `page`, `limit` **máx. 200**, `extended=1` (añade datos de artista y el flag *loved*) | No |
| Evolución temporal | `user.getWeeklyArtistChart` / `…TrackChart` / `…AlbumChart` + `getWeeklyChartList` | Charts por semana; permite detectar tendencias y novedades del gusto | No |
| Tags / géneros del usuario | `user.getTopTags` | Ídem; mide lo que el usuario etiqueta, 1 elemento en la cuenta real [MEDIDO R6]: **no es perfil de género**, no se usa (ADR-0035) | No |
| Tags propios por entidad | `user.getPersonalTags` | — | No |
| **Artistas similares** | `artist.getSimilar` | `artist` o `mbid`, `limit`, `autocorrect`. Devuelve **`match` entre 0 y 1** | No |
| **Pistas similares** | `track.getSimilar` | `track`+`artist` o `mbid`, `limit`, `autocorrect`. Devuelve `match` 0..1 [MEDIDO R1]; **vacío con HTTP 200 y sin error en pistas recientes**, no se usa (ADR-0035) | No |
| Tags de un artista | `artist.getTopTags` | Devuelve tags con `count` [MEDIDO R4]; el ejemplo oficial no lo muestra | No |
| Top del artista | `artist.getTopTracks` | `limit`, `page`; devuelve playcount y **listeners** | No |
| Exploración por género | `tag.getTopTracks`, `tag.getTopArtists`, `tag.getSimilar` | `limit` (def. 50), `page`. **Global, no personalizado** | No |
| Contexto global/geográfico | `chart.*`, `geo.*` | Global | No |

Detalle relevante: **casi todas las lecturas de perfil no requieren `sk`**, solo `api_key` + el `user` (que obtenemos del campo `name` que devuelve `auth.getSession` **[OFICIAL]**). La `sk` solo es imprescindible para **escrituras**: `track.scrobble`, `track.updateNowPlaying`, `track.love`, `track.unlove`.

**Medido [R1, R3, R6]:** `mbid` poco fiable, no es identidad. Error 6 con HTTP 200 en pista o artista desconocido; `user.*` de usuario inexistente da 404 y 6, salvo `user.getTopTags`, que da 200 vacío. `error` del cuerpo antes que el código HTTP.

### 6.3 ¿Dan para generar mixes decentes? — respuesta a la pregunta explícita de D-14

**Sí, las señales son suficientes para las estrategias que enumera D-13**, con este mapeo:

- **Daily Mix / Artist Mix:** semillas de `user.getTopArtists` (periodo corto) → expansión con `artist.getSimilar` (`match`) → material con `artist.getTopTracks`.
- **Discovery Mix:** `artist.getSimilar` de artistas top filtrando los que ya aparecen en `user.getTopArtists`/`getRecentTracks` (es decir, descubrimiento = similares **no** escuchados).
- **Deep Cuts:** `artist.getTopTracks` invertido/por la cola, cruzado con `user.getRecentTracks` para excluir lo ya muy escuchado. Profundidad: `mbid` y calidad caen con la página [MEDIDO R3].
- **Genre Mix:** `artist.getTopTags` de los artistas top del usuario, por `count` → `tag.getTopTracks`. `user.getTopTags` no sirve (ADR-0035).
- **Melora Radio:** `artist.getSimilar` + `artist.getTopTracks` desde el artista de la semilla: similitud **por artista**. `track.getSimilar` vacío en pistas recientes [MEDIDO R1] (ADR-0035).

**Pero hay dos límites reales que el owner debe conocer:**

1. **Last.fm devuelve nombres, no identificadores reproducibles.** Los resultados son `artist` + `track` (+ `mbid` a veces). **No hay ningún ID de YouTube Music.** Cada candidato de cada mix debe pasar por el pipeline de matching de D-33 contra YouTube Music. Un mix de 50 pistas puede implicar decenas de búsquedas en YTM, más el coste de "Needs your pick" cuando la confianza sea baja. Esto es coste, latencia y fragilidad acumulada, y es el mayor riesgo operativo de D-13/D-14.
2. **Un usuario con Last.fm vinculado pero sin historial no produce nada.** Una cuenta nueva, o un perfil con privacidad restringida, no da señales suficientes. **RESUELTO por D-49:** estado explícito `Personalization warming up`, sin fabricar mixes de relleno; la métrica compuesta y sus umbrales viven en ADR-0014 (D-74).

---

## 7. Límites, cuotas y condiciones de uso

### 7.1 Rate limits **[OFICIAL]** `/api/intro`, `/api/errorcodes`

- **No hay ningún límite numérico publicado.** La doc dice literalmente *"Be reasonable in your usage of the API"* y advierte de suspensión por *"continuously making several calls per second"* o por un número excesivo de llamadas.
- **Error 29 — "Rate limit exceeded - Your IP has made too many requests in a short period"**. Es **por IP**, dato relevante: en Melora todas las llamadas salen de la IP del servidor y **se agregan entre todos los usuarios de la instancia**. Una sincronización masiva de loved tracks o una regeneración simultánea de mixes de N usuarios puede disparar el 29 para toda la instancia.
- **Error 26 — API key suspended** ("This application is not allowed to make requests to the web services"): el riesgo último de abusar.
- Cabecera **User-Agent identificable obligatoria**.

**Requisito de arquitectura derivado:** un **rate limiter global por instancia** delante del cliente de Last.fm (no por usuario), con cola, backoff exponencial ante 29/11/16 y prioridad (scrobbles y now playing por delante de la generación de mixes). **Diseño completo del presupuesto centralizado en §11.3.** El *backoff* ante 29 es decisión de Melora, no oficial, aunque este apartado vaya bajo [OFICIAL] (enmienda ADR-0034 / §2, 2026-10-30).

### 7.2 Términos de servicio **[OFICIAL]** `/api/tos`

Cláusulas que afectan directamente al diseño:

| Cláusula | Texto/idea | Impacto en Melora |
|---|---|---|
| **3.1** | *"You are permitted to use the Last.fm Data solely for non-commercial purposes"* | Melora self-hosted personal encaja (D-51). Cualquier explotación comercial exige acuerdo aparte (`partners@last.fm`, `/api/intro`). Ver **§11.6**. |
| **4.3.4** | *"The 'Reasonable Usage Cap' is a maximum of 100 MB"* de datos de Last.fm almacenados/cacheados | Pone un techo explícito a nuestra caché de perfiles, similares y tags. Exige política de retención y purga. Ver **§11.2**. |
| **2.7 / 4.2.2** | Atribución: créditos a Last.fm, botones "powered by AudioScrobbler" y enlaces a las páginas de artista/álbum/pista | **Requisito de UI (D-50).** El recurso de botones oficial está caído. Ver **§11.4**. |
| **2.6** | *"You must only use Last.fm's web services as documented… must not gather any other data from Last.fm in any other way"* | **Prohibido scrapear Last.fm.** Todo lo que no esté en la API documentada, no se hace. |
| **4.4** | Last.fm fija y aplica límites a discreción; no se pueden eludir | Refuerza §7.1. |
| **9.3** | Al terminar, *"delete all Last.fm Data in Your possession or control"* | Debe existir una operación real de purga de datos derivados de Last.fm, coherente con el desvinculado de D-15 y el borrado de usuario de D-24. Ver **§11.5**. |

---

## 8. Errores relevantes **[OFICIAL]** `/api/errorcodes`

Tabla parcial. La completa y la reacción vinculante por método están en ADR-0034 §6 y `docs/research/lastfm-official/guia-implementacion-m22.md` §2.3 (enmienda ADR-0034 / §6, 2026-10-30).

| Código | Significado | Tratamiento en Melora |
|---|---|---|
| 4 | Authentication failed | No reintentar. **Depende del método:** en `auth.*`, como en M21; con `sk`, pausa de ese usuario sin `auth_error` hasta M14 (enmienda ADR-0034 / §6, 2026-10-30) |
| 8 | Operation failed — most likely the backend service failed | **Contradicción oficial** (`errorcodes` pide reintentar; `/api/scrobbling`, no). En `track.scrobble`, `unconfirmed`; en love y unlove, reintento con backoff (enmienda ADR-0034 / D-294.4, 2026-10-30) |
| **9** | **Invalid session key — Please re-authenticate** | Marcar `auth_error`, avisar sin borrar datos y pedir revinculación; `[INFERENCIA]` que una revocación lo produzca, hasta M14 (enmienda ADR-0034 / §6, 2026-10-30) |
| 10 | Invalid API key | Error de configuración de instancia; estado "Error de autenticación" en Administración |
| 11 | Service offline | Reintento con backoff |
| 13 | Invalid method signature | Bug de firma; no reintentar, alertar |
| 14 | Unauthorized Token — this token has not been authorized | El usuario aún no ha autorizado; no es un fallo. Reintentar `auth.getSession` o esperar. No lo describe la documentación: **medido** en M21 (enmienda ADR-0034 / §9, 2026-10-30) |
| 16 | Temporarily unavailable | Reintento con backoff |
| **26** | **API Key Suspended** | Parada global de la integración + alerta al admin |
| **29** | **Rate Limit Exceded** (sic, así en el original) | Backoff exponencial global de instancia + reducir concurrencia |

Todos los errores deben distinguir claramente **fallo de instancia** (api key) de **fallo de usuario** (sesión revocada), porque las acciones correctivas y los permisos son distintos.

---

## 9. Contrato propuesto para Melora

### 9.1 Operaciones del puerto (borrador para el ADR)

`LastFmProvider` implementa dos abstracciones ya fijadas por D-13/D-14: `RecommendationProvider` y, para lo demás, un puerto propio de "cuenta vinculada + scrobbling".

| Operación | Métodos Last.fm | Requiere `sk` |
|---|---|---|
| `beginLink(userId)` | `auth.getToken` | No (firma con secret) |
| `completeLink(token)` | `auth.getSession` | No |
| `unlink(userId)` | — (local; la revocación real la hace el usuario en Last.fm) | — |
| `updateNowPlaying(userId, track)` | `track.updateNowPlaying` | Sí |
| `scrobbleBatch(userId, hasta 50)` | `track.scrobble` | Sí |
| `love(userId, artist, track)` / `unlove(...)` | `track.love` / `track.unlove` | Sí |
| `listLovedTracks(user, page)` | `user.getLovedTracks` | No |
| `getTasteProfile(user)` | `user.getTopArtists`, `getTopTracks`, `getTopTags`, `getRecentTracks` | No |
| `getSimilarArtists(artist)` | `artist.getSimilar` | No |
| `getTagTracks(tag)` | `tag.getTopTracks` | No |
| `purgeUserData(userId)` | — (local) | — |
| `purgeInstanceData()` | — (local, ToS 9.3) | — |

Nota de diseño: **separar el cliente "escritura" (necesita `sk`, es privado por usuario, es una cola) del cliente "lectura" (solo `api_key`, cacheable, compartible)**. Tienen requisitos de seguridad, de reintento y de caché completamente distintos.

### 9.2 Datos que Melora guarda por usuario

| Dato | Origen | Sensibilidad | Retención |
|---|---|---|---|
| `lastfm_username` (`name` de `auth.getSession`) | Last.fm | Personal | Mientras esté vinculado |
| **`session_key` (`sk`)** | Last.fm | **SECRETO. Cifrado en reposo. Nunca al cliente. Nunca en logs.** | Hasta desvincular; purga inmediata al desvincular o borrar usuario (D-24, ToS 9.3) |
| `subscriber` | Last.fm | Bajo | **No se guarda**: sin consumidor (ADR-0033) (enmienda ADR-0034 / §9, 2026-10-30) |
| Estado de sincronización de loved (identidad canónica, último estado, origen del cambio, timestamp) | Melora | Privado por usuario | Mientras esté vinculado (D-44 anti-bucles) |
| Outbox de scrobbles | Melora | Privado por usuario (**revela historial de escucha**) | Hasta confirmación + ventana corta |
| Caché de perfil de gusto (top artists/tracks/tags) | Last.fm | Privado por usuario | TTL corto; sujeto al cap de 100 MB (ToS 4.3.4) |
| Caché de similares/tags por artista | Last.fm | **No personal**, compartible en la instancia | TTL; cuenta para el cap de 100 MB |
| `token` de vinculación pendiente | Melora | Sensible (un solo uso) | ≤ 60 min, borrado al consumirse |

### 9.3 Secretos de instancia

| Secreto | Tratamiento |
|---|---|
| **API key** | Configuración de instancia. Viaja en cada petición a Last.fm, así que no es un secreto fuerte, pero **no** debe exponerse innecesariamente al cliente. |
| **Shared secret** | **Secreto fuerte.** Cifrado en reposo, nunca al cliente, nunca en logs, actualizable y borrable. Mismo tratamiento que exige D-29 para los secretos de YouTube, pero **almacenado por separado** (D-29 lo pide explícitamente). |

La UI de Administración solo muestra estados (Configurado / No configurado / Error de autenticación), nunca el valor — coherente con D-29.

---

## 10. Riesgos y puntos a elevar

| # | Riesgo | Severidad | Nota |
|---|---|---|---|
| R1 | **HTTPS funciona [OBSERVADO] pero no está documentado ni garantizado por Last.fm [NO VERIFICADO]**. La `sk` viaja en cada llamada autenticada | Media (bajada desde Alta tras §11.1) | Usar HTTPS siempre y fallar cerrado; test de arranque; monitorizar regresiones |
| R2 | **Last.fm no ofrece idempotencia de scrobbles**, pese a lo que exige D-43 | Media | Obligación de outbox propio; documentar en ADR |
| R3 | **Los *unloves* no son detectables de forma incremental** (D-44) | Media | Obliga a resincronización completa periódica |
| R4 | **Error 29 es por IP**: el rate limit se comparte entre todos los usuarios de la instancia | Alta | Presupuesto centralizado por instancia (§11.3) |
| R5 | **Último eslabón: cada recomendación necesita matching contra YouTube Music** (D-33) | Alta | Coste y fragilidad del pipeline de mixes |
| R6 | `track.love`/`unlove` se direccionan **por nombre**, no por ID | Media | Desajustes estructurales. En love no existe `autocorrect` y en M22 las correcciones se ignoran; el unlove usa los nombres enviados (enmienda ADR-0034 / D-293.15, §7, 2026-10-30) |
| R7 | **ToS: uso no comercial, cap de 100 MB, atribución obligatoria, prohibido scrapear** | Media | §11.2, §11.4, §11.6 |
| R8 | Límite diario de scrobbles y ventana de timestamps no documentados | Media | Riesgo para backfill masivo |
| R9 | Cada instancia necesita su propia cuenta de API de Last.fm y su callback registrado | Media | Si el admin no la crea, **toda** la instancia se queda sin recomendaciones (D-14) |
| R10 | Session key sin caducidad: un secreto permanente por usuario en nuestra base de datos | Media | Cifrado fuerte y purga en desvinculación/borrado |
| **R11** | **El cap de 100 MB, no el rate limit, es probablemente el techo real de escalado de la caché de similares en instancias con muchos usuarios** | **Alta** | Presupuesto de bytes + LRU obligatorios (§11.2). Tensión directa con D-13/D-14 |
| **R12** | **El asset de atribución que exige el ToS 2.7 (`last.fm/resources`) devuelve 404**: la obligación literal no se puede cumplir con lo publicado | Media | Requiere confirmación externa con Last.fm (§11.4). No inventar texto |
| **R13** | Desvincular en Melora **no** revoca la sesión en Last.fm; no hay método de revocación en la API | Media | La UI no debe afirmar "acceso revocado"; enlazar a los ajustes de aplicaciones de Last.fm (§11.5) |

### Preguntas abiertas para el owner

1. **Usuario con Last.fm vinculado pero sin señales suficientes** (cuenta nueva o perfil restringido): ¿qué muestra Home? D-14 solo define el caso "no vinculado". Se necesita un tercer estado. **PENDIENTE.**
2. ~~Atribución obligatoria de Last.fm en la UI~~ → **RESUELTA por D-50.** Ubicación aprobada. Queda el bloqueo externo de §11.4: el texto/logo exacto no está publicado y hay que confirmarlo con Last.fm.
3. ~~Uso no comercial~~ → **RESUELTA por D-51** (v1 self-hosted, personal, no comercial). Condiciones y escenarios de cambio en §11.6.
4. **Fallback sin callback** (§2.2.2): **RESUELTO.** Se implementa en v1 junto al callback, para instancias en LAN sin URL pública estable (ADR-0012).
5. ~~Política ante timeout de scrobble sin respuesta~~ → **RESUELTA por D-293.3:** posible pérdida, nunca duplicado (enmienda ADR-0034 / D-293.3, 2026-10-30).
6. ~~Presupuesto de API por instancia (§11.3): 1–2 req/s sostenido, 5 req/s pico, concurrencia ≤ 4~~ → **Superado:** una sola cifra, en el worker una petición cada vez con intervalo mínimo configurable, por defecto 1 s. Es presupuesto interno de Melora, no un límite de Last.fm (enmienda ADR-0034 / §2, D-295.1, 2026-10-30).
7. **Presupuesto de caché (§11.2): RESUELTO por D-64.** El owner fija un objetivo interno conservador de **50 MB por instancia**, con margen frente al techo externo de 100 MB, y acepta no persistir imágenes, bios ni historial crudo de Last.fm.

---

## 11. Verificación bloqueante solicitada por el owner — 2026-09-12

> Alcance: solo documentación y observación. **No se usaron credenciales reales, no se autenticó ninguna cuenta, no se envió ninguna `sk`, `api_sig`, API key ni shared secret.** Las sondas HTTPS fueron peticiones GET anónimas a endpoints públicos.

### 11.1 HTTPS — BLOQUEANTE

> **VEREDICTO: HTTPS VERIFICADO EN LA PRÁCTICA (observado, 2026-09-12) — NO VERIFICADO EN LA DOCUMENTACIÓN OFICIAL (Last.fm no lo documenta ni lo garantiza por escrito).**

Son dos cosas distintas y ambas importan. Detalle:

#### A. Lo que dice la documentación — **[VERIFICADO-DOC, en sentido negativo]**

| Fuente (consultada 2026-09-12) | Cita verbatim | Esquema |
|---|---|---|
| `https://www.last.fm/api/intro` | *"The API root URL is located at http://ws.audioscrobbler.com/2.0/"* | `http://` |
| `https://www.last.fm/api/scrobbling` | URL de envío indicada como `http://ws.audioscrobbler.com/2.0/` | `http://` |
| `https://www.last.fm/api/show/album.getInfo` | Ejemplo: `http://ws.audioscrobbler.com/2.0/?method=album.getinfo&api_key=YOUR_API_KEY&artist=Cher&album=Believe&format=json` | `http://` |

**Ninguna página oficial de Last.fm consultada menciona HTTPS, SSL o TLS para la API.** No existe changelog público de la API donde buscar un anuncio. No se encontró ninguna comunicación oficial de Last.fm (docs, blog, soporte) que declare HTTPS soportado, recomendado o comprometido. → **[NO VERIFICADO]** **Corrección:** las páginas oficiales sí mencionan HTTPS, sólo para móvil; POST de escritura por HTTPS medido en M1 (enmienda ADR-0034 / M1, 2026-10-30).

Repositorios oficiales: `github.com/lastfm/liblastfm` se autodescribe como *"officially supported software developed by Last.fm staff"* **[VERIFICADO-DOC]**, pero su README no menciona el esquema ni el host, y no se pudo leer el fichero que construye la URL (las rutas raw probadas devolvieron 404). **No aporta confirmación ni desmentido.** → **[NO VERIFICADO]**

#### B. Lo que hace el servidor — **[OBSERVADO 2026-09-12, sin credenciales]**

| Sonda (GET, anónima) | Resultado |
|---|---|
| `https://ws.audioscrobbler.com/` | Handshake TLS completado, cadena de certificado aceptada por el cliente (no se desactivó la verificación) y el servidor devolvió contenido propio de Last.fm: *"Please visit https://www.last.fm/api"*. |
| `https://ws.audioscrobbler.com/2.0/?method=chart.gettopartists&format=json` | **HTTP 400** — respuesta de la **capa de aplicación**, no error de conexión ni de certificado. 400 es la respuesta esperable ante la falta del parámetro obligatorio `api_key`. |
| `https://ws.audioscrobbler.com/2.0/?method=auth.getSession&format=json` | **HTTP 400**, igual que la anterior. Sin `token`, sin `sk`, sin firma. |

**Lectura correcta de estas sondas:** el hecho de recibir un **código HTTP de la aplicación** (400) y un **cuerpo servido por Last.fm** demuestra que el handshake TLS se completó y que el servicio `/2.0/` está efectivamente atendiendo sobre HTTPS en el mismo host. Un fallo de TLS o un certificado inválido habrían producido un error de conexión/certificado, no un 400.

#### C. Lo que NO se comprobó — **[NO VERIFICADO]**

- Versión mínima de TLS, suites aceptadas, presencia de HSTS, soporte de OCSP stapling, emisor y caducidad exacta del certificado.
- Si el POST de escritura (`track.scrobble`, `track.love`, `track.updateNowPlaying`) se comporta igual sobre HTTPS — **requiere credenciales, y esta investigación no las usa**. Debe comprobarse en la primera prueba de integración real.
- Si `http://` redirige a `https://` o si Last.fm penaliza/bloquea HTTPS de algún modo.
- Si el certificado valida desde cualquier red/instancia (p. ej. con proxies corporativos o inspección TLS). **[SUPOSICIÓN]** que sí; no es un hecho.
- Durabilidad: que Last.fm mantenga HTTPS en el futuro. Sin compromiso documentado, **puede desaparecer sin aviso**. **[SUPOSICIÓN]** que se mantendrá.

#### D. Consecuencias obligatorias para el diseño (ADR-0012)

1. **Todo el cliente de Last.fm usa `https://ws.audioscrobbler.com/2.0/`.** El esquema no es configurable por el admin; no se expone una opción de "permitir HTTP".
2. **Fallar cerrado.** Si el handshake TLS falla o el certificado no valida, la llamada se aborta y se marca la integración como degradada. **Nunca** se reintenta sobre `http://`. **Nunca** se desactiva la verificación de certificado (regla `security.md`).
3. **Test de arranque/integración** que confirme que el endpoint responde sobre HTTPS con certificado válido, y alerta al admin si deja de hacerlo. Es la mitigación de que el soporte no sea contractual.
4. **La URL de autorización del usuario** (`https://www.last.fm/api/auth/…`) también se construye con `https://`, aunque la doc la muestre con `http://`.
5. **El ADR debe registrar explícitamente** que el transporte seguro es **observado, no contractual**, y que R1 queda abierto como riesgo residual monitorizado, no cerrado.

**Para el owner, sin rodeos:** se puede proceder con ADR-0012 y diseñar el envío de session keys sobre HTTPS. La salvedad honesta es que Last.fm no lo garantiza por escrito; nos apoyamos en comportamiento observado más una defensa de fallo cerrado. Si el owner exige una garantía contractual antes de enviar `sk`, entonces la única vía es pedirle confirmación por escrito a Last.fm (`partners@last.fm` / soporte de API), y eso sí sigue **[NO VERIFICADO]**.

---

### 11.2 Límite de caché de 100 MB (ToS 4.3.4)

#### A. Cláusula exacta **[VERIFICADO-DOC]** `https://www.last.fm/api/tos`, 2026-09-12

Cláusula **4.3.4** (verbatim, extracto relevante):

> *"the licence granted to You is temporary and restricted to a small portion of Last.fm Data available via the API, not to exceed the Reasonable Usage Cap in total at any time. Any use, storage, publication, distribution, communication, making available or otherwise of Last.fm Data in excess of the Reasonable Usage Cap is strictly prohibited. The 'Reasonable Usage Cap' is a maximum of 100 MB, as may be updated by Last.fm from time to time."*

La misma cláusula exige además *"suitable caching in accordance with the HTTP headers sent"* **[VERIFICADO-DOC]** — es decir, **respetar las cabeceras de caché de Last.fm es una obligación contractual, no una optimización**.

Definición de **"Last.fm Data"** (verbatim) **[VERIFICADO-DOC]**:

> *"any data, images, text, content or other information or materials made available to You by Last.fm through the API."*

Restricciones acompañantes **[VERIFICADO-DOC]**: 4.3.1 no imponer términos que alteren la licencia; 4.3.2 no aplicar DRM sobre los datos; **4.3.3 *"You must not sub-license the Last.fm Data to a third party."***

#### B. Qué cuenta como "datos cacheados"

La definición es **amplísima**: *cualquier* dato, imagen, texto o contenido devuelto por la API. Por tanto **cuenta**:

- Top artists / tracks / albums / tags del usuario, con sus playcounts, rangos, mbids, urls e imágenes.
- Recent tracks (historial de scrobbles) tal como lo devuelve Last.fm.
- Loved tracks devueltos por `user.getLovedTracks`.
- Similares (`artist.getSimilar`, `track.getSimilar`) con sus valores `match`.
- Tags de artista, charts globales, resultados de `tag.getTopTracks`.
- Bios, wikis, imágenes de artista/álbum, listeners, correcciones.
- `name` y `subscriber` devueltos por `auth.getSession`.

**No cuenta** (**[SUPOSICIÓN]** razonada; el ToS no lo distingue explícitamente): datos originados en Melora — identidad canónica interna, historial de reproducción propio de Melora, outbox de scrobbles construido a partir de reproducciones locales, estado de sincronización expresado en identificadores propios. **Advertencia:** en cuanto un campo se copia literalmente de una respuesta de Last.fm (p. ej. el nombre exacto tal y como lo devuelve la API, o su `url`), vuelve a ser Last.fm Data. Ante la duda, contarlo.

#### C. ¿Por instancia o por usuario? — **[NO VERIFICADO explícitamente]**

El ToS dice *"the licence granted to **You** … not to exceed the Reasonable Usage Cap **in total at any time**"*. "You" es el licenciatario que acepta el ToS y posee la cuenta de API. En Melora, **cada instancia self-hosted registra su propia cuenta de API** (R9), de modo que el licenciatario es la instancia.

→ **Lectura conservadora, y la que Melora debe implementar [SUPOSICIÓN sobre texto verificado]: el cap de 100 MB es POR INSTANCIA, agregando a todos sus usuarios.** No es 100 MB por usuario. Cualquier otra lectura es más arriesgada y no está respaldada por el texto.

#### D. Cómo cumplirlo en un servidor multiusuario

1. **Contador de bytes real, no estimado.** Toda escritura de datos derivados de Last.fm pasa por una capa que contabiliza el tamaño serializado persistido, etiquetado por categoría y por `user_id`.
2. **Umbrales (D-64, sustituyen a los 80/100 MB que proponía la versión anterior):** aviso al llegar a **40 MB**, objetivo interno **50 MB** (purga LRU agresiva) y **100 MB** como techo externo del ToS que nunca debe alcanzarse. El margen deliberado absorbe la imprecisión de medida y deja holgura frente al límite contractual.
3. **No persistir respuestas crudas.** Normalizar a un modelo mínimo y guardar solo los campos que alguna estrategia de mix usa realmente. Descartar en el parser todo lo demás.
4. **No persistir imágenes ni textos largos** (bios, wikis). Son lo que más pesa y lo que menos aporta al motor de recomendaciones. Las imágenes de Last.fm **no se usan en absoluto, ni por URL** (ToS 5.1.8) (enmienda ADR-0034 / D-294.8, 2026-10-30).
5. **Respetar las cabeceras HTTP de caché** de Last.fm (obligación literal de 4.3.4) además del TTL propio; usar el más restrictivo de los dos.
6. **Cuota derivada por usuario** para la parte personal: `presupuesto_perfil / n_usuarios_vinculados`, recalculada al alta/baja, para que un usuario con un historial enorme no consuma el cap de toda la instancia.
7. **Purga LRU por categoría** con prioridades de conservación: loved tracks (alta) > perfil de gusto agregado > similares > charts globales (baja).
8. **Métrica expuesta al admin** (bytes usados frente al objetivo de 50 MB, con desglose por categoría) y alerta al superar los 40 MB.

#### E. Qué datos derivados de Last.fm tendría que limitar Melora — decisión concreta

| Dato derivado | Política obligatoria |
|---|---|
| **Perfil de gusto por usuario** (top artists/tracks/albums/tags) | Top-N acotado (p. ej. 200 artistas, 200 pistas, 50 tags) y **solo 2–3 `period`**, no los 6 disponibles. Solo nombre normalizado + playcount + mbid. TTL corto. |
| **Historial (`user.getRecentTracks`)** | **NO persistir el historial de Last.fm.** Consumirlo en streaming para calcular agregados (frecuencias, recencia) y descartar el crudo. Melora ya tiene su propio historial de reproducción, que no es Last.fm Data. |
| **Loved tracks** | Sí hay que persistirlos: sin el conjunto completo no se detectan *unloves* (§5.2). Guardar **solo** `(artista, pista, uts)` normalizados. Nada más. Es el dato de Last.fm con mayor justificación de persistencia. |
| **Similares y tags por artista** (caché compartida de instancia) | **El que más crece.** Top-N por artista (p. ej. 20 similares, 10 tags), solo `(nombre, match)`. TTL + LRU estricto. Es el primer candidato a purga. |
| **Charts globales / `tag.getTopTracks`** | TTL corto, no persistencia a largo plazo. Regenerables baratos. |
| **Imágenes, bios, wikis, urls redundantes** | **No persistir nunca.** Las imágenes tampoco se usan, ni por URL (enmienda ADR-0034 / D-294.8, 2026-10-30). |
| **`name` / `subscriber`** de la vinculación | Se persisten (son mínimos y necesarios), pero cuentan para el cap y se borran al desvincular (§11.5). |

**Elevar al owner (R11):** con muchos usuarios y muchos artistas semilla, la caché de similares puede alcanzar 100 MB antes que el rate limit se convierta en problema. **El cap de 100 MB es probablemente el techo real de escalado de los mixes en una instancia**, y obliga a recalcular más (más llamadas) o a cachear menos. Es una tensión directa con D-13/D-14 que el ADR debe reconocer.

---

### 11.3 Rate limit compartido por IP y presupuesto centralizado por instancia

#### A. Política oficial — **[VERIFICADO-DOC]** `/api/errorcodes` y `/api/intro`, 2026-09-12

Error **29**, verbatim del listado oficial (incluida la errata del original):

> *"Rate Limit Exceded - Your IP has made too many requests in a short period, exceeding our API guidelines"*

`/api/intro`, verbatim:

> *"Be reasonable in your usage of the API and ensure you don't make an excessive number of calls as that can impact the reliability of the service to you and other users."*
> *"Your account may be suspended if your application is continuously making several calls per second or if you're making excessive calls."*
> *"We encourage best practice implementation, for example, if you're making a web application, try not to hit the API on page load."*
> *"Please use an identifiable User-Agent header on all requests. This helps our logging and reduces the risk of you getting banned."*

ToS **4.4**, verbatim:

> *"Last.fm sets and enforces limits on use of the API to prevent abuse and ensure reliability of service (e.g. limiting the number of API requests that you may make or the number of users you may serve), in our sole discretion. You agree to, and will not attempt to circumvent, such limitations."*

Escalada: error **26** — *"API Key Suspended - This application is not allowed to make requests to the web services"* **[VERIFICADO-DOC]**.

**[NO VERIFICADO]:** no existe ningún límite numérico publicado, ni ventana, ni cabecera `Retry-After`, ni cabeceras de cuota. La cifra que circula por internet de "5 peticiones/segundo promediadas en 5 minutos" **no aparece en la documentación oficial actual** — tratarla como folclore, no como hecho, y no codificarla como si Last.fm la hubiera publicado.

**Confirmación del punto crítico para Melora:** el límite es **por IP** (texto del error 29) **y** por cuenta/aplicación (texto de suspensión en `/api/intro`). En Melora, **todos los usuarios de una instancia comparten IP y API key**, luego comparten ambos límites. La decisión del owner de un presupuesto centralizado por instancia es la correcta y la única defendible.

#### B. Qué consume presupuesto

- **Consume:** *toda* petición HTTP a `ws.audioscrobbler.com`, sin excepción — incluidas las lecturas que no requieren `sk` (`user.getTopArtists`, `artist.getSimilar`, `tag.getTopTracks`…), que son la mayoría del volumen.
- **No consume:** cualquier respuesta servida desde la caché local de Melora; y la navegación del usuario a `https://www.last.fm/api/auth/…`, porque la hace **su** navegador desde **su** IP, no el servidor.
- Regla de diseño: **una única puerta de salida.** Ningún módulo puede llamar a Last.fm sin pasar por el cliente central con presupuesto. Esto debe ser una invariante verificable (un solo componente con acceso HTTP a ese host).

#### C. Clases de tráfico y prioridad

| Prioridad | Clase | Métodos | Carácter |
|---|---|---|---|
| **P0** | Vinculación | `auth.getToken`, `auth.getSession` | Interactivo, poco frecuente. **Nunca debe quedar detrás de un lote** |
| **P1** | Escritura interactiva | `track.love`, `track.unlove`, `track.updateNowPlaying` | El usuario espera respuesta. `updateNowPlaying` **no se reintenta** (regla oficial) |
| **P2** | Scrobbles | `track.scrobble` | Lotes de 50, FIFO por usuario. Tolera retraso. Evita pérdida y desorden, pero hay `unconfirmed` y ventana de 14 días (enmienda ADR-0034 / D-293.3, D-293.6, 2026-10-30) |
| **P3** | Sync incremental de loved | `user.getLovedTracks` página 1 | Barato, frecuente |
| **P4** | Perfil de gusto y mixes | `user.getTop*`, `user.getRecentTracks` página 1 con ventana, `user.getWeeklyTrackChart`, `artist.*`, `tag.*`, `chart.*`, `geo.*` (ADR-0035) | Batch, planificable, cacheable |
| **P5** | Resync completo / backfill | `user.getLovedTracks` paginación completa, `user.getRecentTracks` histórico | Masivo, diferible, el primero en sacrificarse |

#### D. Límites concretos recomendados — **[SUPOSICIÓN prudente, NO cifra oficial]**

Al no existir número publicado, se deriva del único límite verbatim ("several calls per second" **continuados** es motivo de suspensión):

| Parámetro | Valor recomendado por defecto | Justificación |
|---|---|---|
| Tasa sostenida global | **1 req/s** en el worker, intervalo mínimo configurable; presupuesto interno, no límite de Last.fm (enmienda ADR-0034 / §2, 2026-10-30) | Queda claramente por debajo de "several calls per second" |
| Pico (token bucket) | ~~5 req de burst~~ Sin pico en M22; se revisa en M23 (enmienda ADR-0034 / §2, D-295.1, 2026-10-30) | Absorbe la interactividad sin ráfagas continuadas |
| Concurrencia máxima | **1** petición cada vez en el worker (enmienda ADR-0034 / §2, 2026-10-30) | Evita paralelismo que multiplique la tasa efectiva |
| Reserva para interactivo (P0+P1) | **20 %** del presupuesto | Garantiza que un backfill no bloquee "Vincular" ni "Me gusta" |
| Techo diario de P4/P5 por usuario | **~1/N del presupuesto diario de esa clase** | Equidad (ver E) |
| Timeout por petición | Auth y Now Playing: 3 s por fase y 8 s total. Escrituras del worker: lectura 15 s y total 30 s (enmienda ADR-0034 / §6, 2026-10-30) | Evita que una petición colgada consuma un slot indefinidamente |

Todos configurables por el admin, **con defaults conservadores**: el coste de ir lento es latencia; el coste de pasarse es el error 26 para toda la instancia.

#### E. Equidad entre usuarios

- **Cola jerárquica:** primero se ordena por clase (P0→P5); **dentro de cada clase, round-robin ponderado (DRR) por `user_id`**. Nunca FIFO global puro, porque un usuario con 20 000 loved tracks monopolizaría la instancia.
- **Cuota por usuario y ventana** en las clases batch (P4/P5): ningún usuario puede consumir más de ~1/N del presupuesto de su clase en una hora. Al agotarla, su trabajo se aplaza y se atiende a otro.
- **Scheduler con cursor, no cron masivo:** la regeneración de mixes recorre usuarios en round-robin con cursor persistente. **Prohibido** un cron que dispare "todos los usuarios a las 03:00" (thundering herd → 29 garantizado). Añadir jitter por usuario.
- **Trabajos largos troceados y reanudables:** un resync completo de loved tracks se ejecuta por páginas, guardando cursor, y cede el turno entre páginas.
- **Prioridad por actividad:** un usuario activo ahora mismo tiene preferencia sobre uno inactivo hace semanas, dentro de su clase.

#### F. Qué hacer al agotarse el presupuesto

| Clase | Comportamiento |
|---|---|
| **P0 / P1** | Se sirven contra la reserva del 20 %. Si también está agotada: error inmediato y claro al usuario ("Last.fm está ocupado, inténtalo en unos minutos"). **No encolar indefinidamente** una acción interactiva. |
| **P2 (scrobbles)** | **Cola; el presupuesto no descarta**, pero hay `unconfirmed` y ventana de 14 días (enmienda ADR-0034 / D-293.3, D-293.6, 2026-10-30). Van al outbox persistente FIFO, que ya existe por §3.3. Es exactamente el escenario que la doc oficial de scrobbling contempla. Vigilar la edad del más antiguo (ver §3.4 "Timestamp was too old"). |
| **P3 / P4 / P5** | **Degradación.** Se aplaza el trabajo y **se sirve la caché aunque esté vencida**. La UI muestra "Recomendaciones actualizándose" / la fecha del último cálculo, nunca un vacío ni un error. |
| **Aviso** | Solo se avisa al **admin** (estado de la integración + métricas). Al usuario final se le informa de forma no técnica y solo cuando afecta a una acción que ha pedido explícitamente. |

#### G. Reacción a los errores

- **29 (rate limit):** *circuit breaker* **global de instancia**. Parar todo el tráfico que no sea P0/P1, bajar la concurrencia a 1, backoff exponencial con jitter (5 s → 10 s → 30 s → … → tope 15 min). Recuperar la tasa nominal solo tras N peticiones consecutivas correctas. Contabilizar cada 29 y exponerlo al admin. **Decisión de Melora, no oficial;** en M22 las cifras y el trato por clase son los de ADR-0034 §2: 60 s, doble en cada 29, tope 1 h (enmienda ADR-0034 / §2, 2026-10-30).
- **11 / 16 (indisponibilidad):** reintento con backoff exponencial + jitter, con límite de intentos; no confundir con 29 (no requiere bajar la tasa nominal). **8:** contradicción oficial; en `track.scrobble`, `unconfirmed`; en love, reintento (enmienda ADR-0034 / D-294.4, 2026-10-30).
- **26 (API key suspended):** **parada total** de la integración, estado "Suspendida" en Administración y alerta al admin. No se reintenta automáticamente: requiere intervención humana con Last.fm.
- **9 (session key inválida):** afecta a **un usuario**, no a la instancia. No dispara backoff global (§1.4, D-15).
- **`track.updateNowPlaying` nunca se reintenta automáticamente** (regla oficial de `/api/scrobbling`).

#### H. Obligaciones transversales

- **User-Agent identificable obligatorio** (`/api/intro`), p. ej. `Melora/<versión> (+<url del proyecto>)`. Sin datos personales ni nombre de usuario en él.
- **No golpear la API en la carga de pantalla** (recomendación oficial explícita): las vistas de Home/mixes leen de caché; el refresco es un trabajo de fondo planificado.
- **Observabilidad mínima:** peticiones por clase y por usuario, tasa de 29/26, profundidad de cada cola, edad del scrobble pendiente más antiguo, bytes de caché (§11.2).
- **Prohibido eludir el límite** (ToS 4.4): nada de múltiples API keys, proxies rotatorios ni reparto por IP. Explicitarlo en el ADR para cerrar la puerta a "soluciones" futuras.

---

### 11.4 Atribución obligatoria (D-50)

#### A. Cláusulas exactas **[VERIFICADO-DOC]** `https://www.last.fm/api/tos`, 2026-09-12

Cláusula **2.7**, verbatim y completa:

> *"You agree to use one of the buttons saying 'powered by AudioScrobbler' from the page located at http://www.last.fm/resources, such button linking back to Last.fm. All links to Last.fm from pages with profile information for a Last.fm User account should link to the appropriate Last.fm User page (example: http://www.last.fm/user/<username>). All links to Last.fm from pages displaying information on an artist, album or track should link to the appropriate catalogue page on Last.fm."*

Cláusula **4.2.2**, verbatim:

> *"Crediting Last.fm in the form set out in Clause 2.7 where You have used Last.fm Data or created a Derivative Work and/or Collective Work that You publish, distribute or otherwise communicate to the public"*

#### B. Hallazgo bloqueante — **[OBSERVADO 2026-09-12]**

**La página que el propio ToS señala como origen de los botones obligatorios, `http://www.last.fm/resources`, devuelve HTTP 404** (comprobado sobre `https://www.last.fm/resources`, sin credenciales). No se localizó ninguna página oficial vigente de brand assets, botones o badges "powered by AudioScrobbler". `https://www.last.fm/about/trackmymusic` existe pero **no ofrece kits de marca ni assets descargables para terceros**.

→ **[NO VERIFICADO]: no existe publicado hoy un texto de atribución exacto, ni un logo/botón oficial descargable, ni unas normas de uso de marca.** **No se inventa ninguna frase de atribución ni legal.** La única frase citable es la del propio ToS ("powered by AudioScrobbler"), que es el *nombre del botón* que Last.fm debía proporcionar, no un texto de atribución aprobado para renderizar por nuestra cuenta.

#### C. Lo que SÍ es obligación verificada y se puede implementar hoy sin inventar nada

1. **Enlaces de vuelta a Last.fm** (2.7, texto explícito y accionable):
   - En la pantalla de la cuenta vinculada, enlazar al perfil del usuario: `https://www.last.fm/user/<username>`.
   - En cualquier pantalla que muestre información de artista, álbum o pista **procedente de Last.fm**, enlazar a su página de catálogo en Last.fm. **Usar el campo `url` que devuelve la propia API** para cada entidad, en lugar de construir la URL a mano (evita enlaces rotos por normalización).
2. **Crédito a Last.fm** (4.2.2) en las ubicaciones ya aprobadas por D-50:
   - **Ajustes → Cuentas vinculadas → Last.fm** (mínimo obligatorio).
   - **Pantallas de mixes y recomendaciones** cuyo contenido derive de datos de Last.fm.
3. **El botón "powered by AudioScrobbler"**: obligación literal de 2.7 **que no se puede cumplir al pie de la letra**, porque el recurso no existe. Debe quedar registrado como incumplimiento conocido y de causa externa, no como olvido.

#### D. Acción requerida antes de congelar la UI — para el owner

Confirmar por escrito con Last.fm (`partners@last.fm` o soporte de la API):

1. ¿Sigue vigente el requisito del botón de `last.fm/resources`, dado que la página devuelve 404?
2. ¿Qué asset, logo, wordmark o marca debe usarse hoy, y con qué normas de uso?
3. ¿Es aceptable una atribución textual acompañada de los enlaces de retorno como sustituto del botón?

La respuesta debe archivarse como evidencia en este documento, con fecha.

**Mientras tanto (postura recomendada):** implementar los puntos C.1 y C.2 con un crédito textual **neutro, redactado por Melora**, que se limite a indicar el origen de los datos y enlace a Last.fm — **sin copiar ni inventar frases legales o de marca de Last.fm** — y dejar reservado en el diseño el hueco del asset oficial. El ADR-0012 debe marcar el texto/logo definitivo como **pendiente de confirmación externa [NO VERIFICADO]**, no como resuelto.

**Nota de marca [NO VERIFICADO]:** "Last.fm" y "AudioScrobbler" son marcas de su titular. Las condiciones de uso del logotipo no están publicadas en el ToS consultado. No usar el logotipo hasta obtener respuesta a D.2.

---

### 11.5 Requisitos de borrado de datos (encaje con D-15 y D-24)

#### A. Cláusulas exactas **[VERIFICADO-DOC]** `https://www.last.fm/api/tos`, 2026-09-12

Cláusula **9.3**, verbatim:

> *"Upon any termination of this Agreement, You must immediately discontinue Your use of the Last.fm API and as soon as reasonably possible delete all Last.fm Data in Your possession or control."*

Cláusula **2.8** (privacidad), obliga a aplicar *"standards of privacy and confidentiality… as stringent as the standards set out in the Last.fm Privacy Policy"* **[VERIFICADO-DOC]**.

Ámbito de "all Last.fm Data": la definición amplia de §11.2.A — *cualquier* dato, imagen, texto o contenido obtenido por la API.

#### B. Alcance real de 9.3 — precisión importante

**9.3 se dispara con la terminación del acuerdo entre la INSTANCIA y Last.fm** (baja de la cuenta de API, revocación por Last.fm, abandono de la integración). **El ToS no regula explícitamente el desvinculado de un usuario individual ni el borrado de un usuario de Melora: [NO VERIFICADO].**

Esas obligaciones vienen de **D-15**, **D-24**, la cláusula **2.8** (estándares de privacidad) y del hecho de que el perfil de Last.fm de un usuario es **dato personal** bajo la invariante del proyecto ("el estado privado del usuario nunca se comparte"). Conviene no atribuir a Last.fm una exigencia que en realidad es nuestra: el resultado es el mismo, pero la trazabilidad de la decisión debe ser honesta.

#### C. Qué obliga a implementar

**C.1 — Desvincular una cuenta (D-15)**

- **Borrado inmediato e irreversible de la `session_key`**: borrar el valor, no "marcar inactivo". Purgar también cualquier copia en caché en memoria y rotar el material derivado.
- Borrado de `lastfm_username`, `subscriber` y de cualquier `token` de vinculación pendiente del usuario.
- Borrado de **todos** los datos derivados de Last.fm de ese usuario: caché de perfil de gusto, loved tracks importados, estado de sincronización, señales de recomendación alimentadas por Last.fm.
- **Purga de la cola de escritura del usuario**: los scrobbles pendientes ya no son entregables. Decisión de producto: **informar al usuario de cuántos se descartarán antes de confirmar** el desvinculado, sólo escuchas. Se descartan, sin envío final (enmienda ADR-0034 / D-293.11, D-295.3, 2026-10-30).
- **Invalidación reactiva (D-15)**: invalidar mixes y recomendaciones dependientes. **Corregido 2026-09-12:** no se recalcula con señales locales, porque **D-14** lo prohíbe; al desvincular, la personalización pasa a **no disponible** (D-66).
- **La caché compartida no personal** (similares/tags por artista) **no** contiene datos del usuario y puede permanecer mientras la instancia siga siendo licenciataria. Debe estar separada físicamente de la caché personal precisamente para permitir esto.
- **[VERIFICADO-DOC, por ausencia] Desvincular en Melora NO revoca la sesión en Last.fm.** No existe ningún método de revocación en la API. La UI **no debe afirmar "acceso revocado"**: debe explicar que Melora ha borrado la sesión y enlazar a los ajustes de aplicaciones de Last.fm para que el usuario revoque el permiso allí (R13).

**C.2 — Borrar un usuario (D-24)**

- Todo lo de C.1, ejecutado de forma **transaccional** como parte del borrado de cuenta, de modo que no pueda quedar una `sk` huérfana si falla un paso posterior.
- Propagación a backups y derivados dentro de la ventana de retención que defina D-24.
- El borrado del usuario **no** debe tocar la caché compartida no personal (que es de la instancia), ni el catálogo global (invariante de deduplicación del proyecto).

**C.3 — Fin de la integración de la instancia (ToS 9.3)**

- Operación de administración explícita **"Purgar todos los datos de Last.fm"** que borra: cachés personales de todos los usuarios, caché compartida de similares/tags/charts, `sk` de todos los usuarios, API key y shared secret.
- Debe existir **de verdad como función**, no solo documentarse. Es la única forma de poder cumplir 9.3 "as soon as reasonably possible".
- Se dispara manualmente por el admin, y se sugiere automáticamente al desconfigurar las credenciales de Last.fm o tras un error 26 permanente.

**C.4 — Trazabilidad y seguridad del borrado**

- Registrar el **evento** de purga (quién, cuándo, qué categorías, cuántos registros) **sin registrar los datos borrados** y **sin registrar jamás la `sk`**.
- Verificar por test que la `sk` no aparece en logs, trazas, mensajes de error ni respuestas de API. Regla de redacción + test de regresión (regla `testing.md`).
- El borrado debe ser idempotente y reejecutable (un fallo parcial se puede reintentar sin dejar residuos).

---

### 11.6 Uso no comercial (D-51)

#### A. Cláusulas exactas **[VERIFICADO-DOC]** 2026-09-12

ToS **3.1**, verbatim:

> *"You are permitted to use the Last.fm Data solely for non-commercial purposes and for no other purpose and subject always to any limitations or conditions as advised to You by Last.fm at any time."*

ToS **3.2**, verbatim:

> *"The permission granted to You at Clause 3.1 is strictly conditional upon Your using the Last.fm Data for non-commercial purposes, as set out above."*

ToS **4.3.3**, verbatim:

> *"You must not sub-license the Last.fm Data to a third party."*

`/api/intro`, verbatim:

> *"If you are planning to use our API for commercial purposes, please contact us via email at partners@last.fm."*

**[NO VERIFICADO]:** el ToS **no define** qué es "non-commercial". No hay guía oficial sobre donaciones, patrocinio de proyectos open source, alojamiento para terceros sin coste, ni sobre si distribuir el software (sin credenciales) constituye uso comercial.

#### B. Encaje de Melora v1 (D-51: self-hosted, personal, no comercial)

Melora v1 encaja en 3.1 **siempre que se cumplan todas** estas condiciones, que pasan a ser requisitos:

1. **Cada instancia registra su propia cuenta de API de Last.fm**, a nombre de su administrador (R9). El licenciatario del ToS es ese admin, no el proyecto.
2. **No se cobra** por Melora ni por el acceso a la instancia; no hay suscripción, tier de pago ni funcionalidad de pago.
3. **No hay publicidad** en ninguna pantalla que muestre datos de Last.fm.
4. **No se revenden, redistribuyen ni sublicencian datos de Last.fm** a terceros (4.3.3). En particular, la API de MeloraServer no debe reexponer datos crudos de Last.fm a clientes de terceros como si fuera un servicio de datos.
5. **No se ofrece la instancia como servicio a terceros** de forma comercial.
6. **Nunca** se empaqueta una API key / shared secret compartida en el binario, el repositorio o la imagen de contenedor. Además de romper `security.md`, una clave compartida expondría a toda la base de usuarios al error 26 y concentraría el rate limit por IP.

**[SUPOSICIÓN]** (no confirmada por Last.fm): distribuir el código de Melora **sin credenciales** no constituye en sí uso de la API, porque el uso lo realiza cada admin con su propia clave. Es la lectura razonable de 3.1, pero no está escrita.

#### C. Qué cambiaría con monetización o distribución comercial

| Escenario futuro | Efecto sobre la integración |
|---|---|
| **Melora de pago / suscripción / tier premium** | 3.1 y 3.2 dejan de cubrirlo. **Requiere acuerdo comercial previo con `partners@last.fm`.** Sin él, la licencia decae y se activa 9.3: borrar todos los datos de Last.fm. |
| **Instancia alojada comercialmente (SaaS)** | Igual que el anterior **y además**: si se usara una sola API key para muchos clientes, se concentraría el rate limit por IP y el cap de 100 MB, multiplicando el riesgo de 26. Inviable sin acuerdo. |
| **Publicidad en la UI** | Asumir que es comercial. Mismo tratamiento. |
| **Reexponer datos de Last.fm a otras apps / API pública de Melora** | Prohibido por 4.3.3 (sublicencia), **con o sin** monetización. |
| **Donaciones / patrocinio del proyecto open source** | **Zona gris no definida por el ToS [NO VERIFICADO].** Consultar antes de aceptarlas si van ligadas al acceso o a funcionalidades. |
| **Cambio a un modelo con usuarios externos masivos** | ToS 4.4 permite a Last.fm limitar *"the number of users you may serve"* a su discreción. Debe preverse que la integración pueda quedar limitada sin aviso. |

#### D. Requisito de arquitectura derivado

La integración con Last.fm debe seguir siendo un **adaptador desconectable** detrás de `RecommendationProvider` (D-13) y del puerto de cuenta vinculada/scrobbling (§9.1), de modo que:

- Apagar Last.fm y purgar sus datos (§11.5 C.3) **no** requiera rehacer el motor de recomendaciones ni el resto del producto.
- Un cambio de modelo de negocio se resuelva desactivando el adaptador, no reescribiendo el núcleo.
- ~~El motor de recomendaciones conserve una ruta de funcionamiento solo con señales locales de Melora.~~ **Corregido 2026-09-12: D-14 lo prohíbe.** Sin proveedor externo vinculado, las recomendaciones y los mixes se consideran **no disponibles**; las señales locales solo **enriquecen** cuando ya hay proveedor. El estado intermedio es D-49 y el motor vive en ADR-0014.

Esto ya lo exigía la arquitectura de puertos; con §11.6 adquiere además valor **legal y de continuidad**, y debe recogerse así en ADR-0012.
