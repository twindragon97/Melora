# ADR-0012: Integración con Last.fm

- Status: Accepted
- Date: 2026-09-12
- **Revisión 2026-09-16 (D-88, D-94):** reaplicación de desvinculaciones tras restaurar, purga determinista del outbox sin envío final y prohibición de guardar session keys en el journal.
- Revisión 2026-09-15 (estructura): la sección *Validation / revisit trigger* ya existía, pero estaba antes de "Qué queda abierto"; se mueve al final, como en el resto de ADR, y se amplía con los triggers pedidos por el owner (cambios de términos, de endpoints y del mecanismo de autenticación, e idempotencia de scrobbles).
- Cierra: el residuo 1 de ADR-0002 ("protocolo real de Last.fm"), el residuo 5 de ADR-0003 (protocolo, seguridad del callback y anti-bucles de la sincronización) y la forma concreta de D-42, D-43, D-44, D-50 y D-51 en la arquitectura.
- Decisiones del owner aplicadas: D-13, D-14, D-15, D-24, D-25, D-29, D-42, D-43, D-44, D-48, D-49, D-50, D-51, D-55, y las decisiones nuevas **D-63 (HTTPS con fallo cerrado)**, **D-64 (presupuesto de caché)**, **D-65 (atribución provisional)**, **D-66 (desvinculación honesta)** y **D-67 (API Budget Manager)**.
- Depende de: ADR-0001 (identidad canónica y matching), ADR-0002 (`RecommendationProvider`, `ExternalAccountProvider`, `ScrobbleSink`), ADR-0003 (módulos 8 Personalization, 9 Playback & History, 10 Integrations, 12 Realtime, 13 Platform), ADR-0004 (PostgreSQL, caché, layout), ADR-0005 (modelo de job, equidad por usuario), ADR-0006 (§10 clave maestra y subclaves, §11 endpoints públicos, §12 callback), ADR-0009 (SSE y catálogo de eventos), ADR-0011 (contrato de API y errores).
- Coordina con: **ADR-0014 (Personalization & Mix Generation)**. Este ADR define **qué señales entran** y cómo se planifica la sincronización de loved tracks; **no** define cómo se generan mixes. El **presupuesto de resolución contra YouTube Music** que consume esa sincronización se define en ADR-0014 §3.3 y aquí solo se aplica (§5).
- Evidencia externa: `docs/specifications/integrations/lastfm.md` (verificación del 2026-09-12, incluida la reverificación bloqueante §11). Se respetan sus marcas **[VERIFICADO-DOC]**, **[OBSERVADO]**, **[SUPOSICIÓN]** y **[NO VERIFICADO]**; este ADR **no promueve** ninguna marca a hecho.
- Revisión 2026-09-15 (D-84, revisión final de consistencia del Architecture Gate): añade al outbox de scrobbles una **política de retención propia**, independiente de la retención de atribución de descargas de D-58 (§4); define qué ocurre con el outbox al **eliminar un usuario** (§10, D-24, D-84.9) y al desvincular; y escribe la equivalencia de las categorías A/B/C de §8 con la clasificación general de ADR-0004 §2.1.
- Revisión 2026-09-15 (D-84.4, alineación de la sincronización de loved tracks con el tope global de ADR-0014 §3.3): la resolución de loved tracks contra YouTube Music **consume `ytm_background_resolutions_per_hour`** en las clases `loved_incremental` y `loved_bulk`, con el mismo reparto equitativo por usuario (§5); se define el estado **`pending_resolution`**, distinto de `FAILED` y de `NEEDS_PICK`, y qué significa `lastfm.loved_sync.completed` cuando quedan pendientes (§5, §13); las **importaciones iniciales se escalonan** con paralelismo acotado (§5); y se refuerza la regla del diff: **un loved pendiente de resolución nunca cuenta como unlove** (§5). Deriva de D-44 y D-84.4; no introduce decisiones de producto nuevas.

---

## Context

Last.fm aparece en cuatro papeles distintos del producto: proveedor de señales para recomendaciones y mixes (D-13, D-14), destino de scrobbles y "now playing" (D-43), origen y destino de loved tracks (D-44) y cuenta vinculada por usuario (D-15, D-42). ADR-0002 ya separó esos papeles en tres puertos, pero dejó abierto el protocolo real, que D-42 prohíbe expresamente asumir como OAuth 2.0.

La investigación verificada devuelve cinco hechos que condicionan todo el diseño:

1. **No es OAuth 2.0** [VERIFICADO-DOC]: token de un solo uso, `session key` (`sk`) sin caducidad, firma `api_sig` con MD5, sin `scope`, sin `state`, sin refresh, sin `Bearer`.
2. **El transporte seguro es observado, no contractual**: `https://ws.audioscrobbler.com/2.0/` responde correctamente sobre TLS [OBSERVADO 2026-09-12], pero **ninguna página oficial documenta HTTPS** [NO VERIFICADO]. La `sk` viaja en cada escritura.
3. **No hay idempotencia de scrobbles** [VERIFICADO-DOC, por ausencia], pese a que D-43 la exige.
4. **No hay push ni deltas**: los *unloves* de Last.fm solo se detectan paginando la lista completa y comparando conjuntos.
5. **No existe endpoint de recomendaciones**: `user.getRecommendedArtists` no está en el índice oficial de métodos y devuelve 404 [VERIFICADO-DOC].

A eso se suman tres límites contractuales: **uso no comercial** (ToS 3.1), **Reasonable Usage Cap de 100 MB** de datos de Last.fm almacenados (ToS 4.3.4), **atribución con un botón cuya página de origen devuelve 404** (ToS 2.7 frente a [OBSERVADO]: `last.fm/resources` → HTTP 404), y un **rate limit no publicado y compartido por IP** (error 29), que en Melora agrega a todos los usuarios de la instancia.

El owner ha resuelto los cinco puntos que quedaban bloqueados o abiertos con D-63 a D-67. Este ADR los convierte en arquitectura.

---

## Options considered

### A. Protocolo de vinculación
1. **Asumir OAuth 2.0** (PKCE, `state`, refresh). **Rechazada por falsedad factual**: el protocolo no existe en Last.fm. D-42 ya advertía de este error.
2. **Flujo mobile** (`auth.getMobileSession`, usuario y contraseña de Last.fm enviados a MeloraServer). **Rechazada**: obliga al usuario a entregar su contraseña de Last.fm a un tercero; incompatible con `.claude/rules/security.md` y con D-42.
3. **Flujo web puro**, confiando la atadura usuario↔autorización a un parámetro propio en el `cb`. **Rechazada**: el protocolo **no define `state`** y que Last.fm preserve query params en `cb` es [NO VERIFICADO]. Construir seguridad sobre comportamiento no verificado es exactamente lo que §0.1 prohíbe.
4. **Elegida: híbrido desktop + callback**, con el token generado por el servidor (`auth.getToken`) y el vínculo `token → user_id` viviendo **en la base de datos de Melora**, más un fallback sin callback.

### B. Transporte
1. **`http://` como documenta Last.fm.** Rechazada: enviaría `sk` y `api_sig` en claro. Incompatible con D-48 y con `security.md`.
2. **HTTPS con degradación automática a HTTP si TLS falla.** Rechazada: convierte un fallo de red en una fuga de credenciales.
3. **Elegida (D-63): HTTPS obligatorio y fallo cerrado.** Si TLS falla, la integración se degrada; el resto de Melora sigue funcionando.

### C. Presupuesto de datos de Last.fm
1. **Apurar los 100 MB del ToS.** Rechazada: el tope es externo, revisable por Last.fm *"from time to time"*, y medir bytes persistidos nunca es exacto.
2. **No cachear nada.** Rechazada: multiplicaría las llamadas y chocaría con el rate limit por IP y con la obligación de *"suitable caching"* de 4.3.4.
3. **Elegida (D-64): objetivo interno conservador de 50 MB por instancia**, con el tope externo de 100 MB como techo duro que nunca se toca.

### D. Ritmo de llamadas
1. **Codificar "5 req/s en 5 minutos"**, cifra que circula por internet. **Rechazada**: no aparece en la documentación oficial actual; es folclore, no un hecho.
2. **Sin control, reaccionando solo al error 29.** Rechazada: el 29 es por IP y castiga a toda la instancia; el 26 (suspensión) es irreversible sin intervención humana.
3. **Elegida (D-67): API Budget Manager centralizado por instancia**, con reparto 20 % interactivo / 80 % fondo, equidad entre usuarios y **adaptación dinámica a lo observado**, sin inventar cifras atribuidas a Last.fm.

---

## Decision

### 1. Transporte: HTTPS obligatorio con fallo cerrado (D-63)

1. **Único origen permitido: `https://ws.audioscrobbler.com/2.0/`.** El esquema **no es configurable**; no existe ajuste de admin, variable de entorno ni parámetro de desarrollo para permitir `http://`. La URL de autorización del usuario se construye también con `https://www.last.fm/api/auth/…`, aunque la documentación la muestre con `http://`.
2. **Nunca** se degrada a HTTP, **nunca** se desactiva la validación de certificado, **nunca** se aceptan certificados inválidos y **nunca** se envía una `session key`, una `api_sig` o el shared secret por un canal que no sea TLS validado. Esto refuerza, sin excepciones, la regla de ADR-0006 §11 ("ninguna opción, en ningún punto del sistema, para desactivar la validación TLS, tampoco en las llamadas salientes a proveedores").
3. **Fallo cerrado con alcance acotado.** Si el handshake TLS falla o el certificado no valida, la llamada se aborta, el `LastFmProvider` publica salud `unavailable` con `error_class = tls_failure` (ADR-0002 §6) y la integración de Last.fm queda **no disponible en su totalidad**. **El resto de Melora sigue funcionando**: catálogo, búsqueda, reproducción, descargas, playlists, biblioteca privada e importación de Spotify no dependen de Last.fm ni comparten su dominio de fallo (ADR-0003 frontera de módulos). Los scrobbles no se pierden por el fallo: se acumulan en el outbox (§4) dentro de su límite de antigüedad.
4. **Sonda de arranque y sonda periódica.** Al arrancar `melora-api` y de forma periódica, una petición anónima comprueba que el endpoint responde sobre HTTPS con certificado válido. Un fallo no impide arrancar el servidor —Last.fm es opcional—, pero marca la integración como degradada y lo expone en Administración (`admin.provider_health_changed`, ADR-0009).
5. **Estado del riesgo, escrito en el propio ADR y no cerrado:**
   - **HTTPS funciona de forma [OBSERVADO] (2026-09-12)**: handshake completado, certificado aceptado sin desactivar la verificación, y respuestas HTTP 400 de la capa de aplicación ante peticiones sin `api_key` —prueba de que `/2.0/` atiende sobre TLS—.
   - **No existe compromiso explícito en la documentación oficial [NO VERIFICADO]**: ninguna página de `last.fm/api/*` menciona HTTPS, SSL ni TLS; los ejemplos oficiales usan `http://`; `liblastfm` no lo confirma ni lo desmiente.
   - **No se comprobó** [NO VERIFICADO]: versión mínima de TLS, suites, HSTS, emisor y caducidad del certificado, comportamiento de los **POST de escritura** sobre HTTPS (requiere credenciales; debe verificarse en la primera prueba de integración real), ni la durabilidad futura del soporte. **POST de escritura por HTTPS: medido** en M1, `docs/research/lastfm-official/mediciones-m22.md` (enmienda ADR-0034 / M1, 2026-10-30).
   - **Consecuencia aceptada:** Last.fm podría retirar HTTPS sin aviso. En ese caso la integración queda no disponible de forma permanente hasta que se obtenga otra vía segura; **no se contempla ninguna alternativa insegura**.
   - **Acción abierta y obligatoria:** solicitar confirmación por escrito a Last.fm (`partners@last.fm` o soporte de la API) sobre el soporte y el compromiso de HTTPS, y archivar la respuesta con fecha en `docs/specifications/integrations/lastfm.md` §11.1. Hasta entonces **R1 permanece abierto como riesgo residual monitorizado**.
   - **El ADR ya no está bloqueado por esa ausencia** (D-63): se procede con transporte observado más defensa de fallo cerrado.

### 2. Ubicación en la arquitectura y puertos

La integración vive **solo** en `integrations/lastfm` (ADR-0003, módulo 10) y se expone al dominio a través de los puertos ya fijados por ADR-0002:

| Puerto (ADR-0002) | Implementación | Responsabilidad en este ADR |
|---|---|---|
| `ExternalAccountProvider` | `LastFmAccountProvider` | §3 vinculación, §8 desvinculación y purga |
| `ScrobbleSink` | `LastFmScrobbleSink` | §4 scrobbles y now playing |
| `RecommendationProvider` | `LastFmRecommendationProvider` | §6 señales (lectura, sin `sk`) |

**Dos clientes HTTP, un solo presupuesto.** Dentro del módulo se separan:

- **Cliente de escritura**: requiere `sk`, es privado por usuario, es una cola, no es cacheable, sus fallos son reintentables con orden. Métodos: `track.scrobble`, `track.updateNowPlaying`, `track.love`, `track.unlove`.
- **Cliente de lectura**: solo `api_key` + `user`, cacheable, compartible dentro de la instancia, sus fallos degradan pero no pierden nada. Métodos `user.*`, `artist.*`, `track.getSimilar`, `tag.*`.

**Invariante verificable (D-67):** ambos clientes salen por **una única puerta**, el API Budget Manager de §7. Ningún otro componente de MeloraServer puede abrir una conexión HTTP a `ws.audioscrobbler.com`. Es una regla de arquitectura comprobable con una prueba de dependencias, igual que la que impide importar `integrations/*` desde el dominio.

**Obligaciones transversales de cliente**: `User-Agent` identificable, del tipo `Melora/<versión> (+<url del proyecto>)`, **sin** nombre de usuario ni dato personal [VERIFICADO-DOC, `/api/intro`]; `format=json`, cerrado: M2 y M7 mostraron la misma información que XML (enmienda ADR-0034 / §8, 2026-10-30); `POST` obligatorio en todos los métodos de escritura, con `method` en el cuerpo; `api_sig` calculada **solo en el servidor**.

**Firma `api_sig` [VERIFICADO-DOC]:** parámetros ordenados alfabéticamente, concatenados como `<nombre><valor>` sin separadores, **excluyendo `format` y `callback`**, con el shared secret al final, y MD5 del resultado. **MD5 es obligatorio por protocolo, no es una elección de Melora**: toda la seguridad recae en mantener secreto el shared secret. Debe documentarse así en el código y en la revisión de seguridad para que no se lea como una debilidad introducida por nosotros. No se usa MD5 en ningún otro punto de Melora.

**Secretos (ADR-0006 §10, D-29):** `api_key` y `shared_secret` son configuración de instancia cifrada con `k_instance_secrets`; la `session_key` de cada usuario se cifra con `k_user_secrets`, con AAD ligada a `(tabla, columna, id de fila, key_version)`. **Nunca** salen del servidor, **nunca** entran en un log, una traza, un mensaje de error ni una respuesta de API; la API expone estados (`configured`, `not_configured`, `needs_update`, `auth_error`), nunca valores.

### 3. Vinculación de la cuenta (D-42, cierra el residuo de ADR-0002)

Flujo elegido, híbrido desktop + callback:

```
1. Cliente: POST /api/v1/me/integrations/lastfm/link       (sesión Melora requerida)
2. Servidor: auth.getToken (firmado)                        -> token de un solo uso, 60 min
3. Servidor persiste (token_hash, user_id, created_at, state = pending)
4. Servidor devuelve la URL de autorización (nunca el shared secret)
5. Cliente abre el navegador del sistema:
   https://www.last.fm/api/auth/?api_key=<key>&token=<token>[&cb=<callback de la instancia>]
6. El usuario autoriza en Last.fm
7. Callback público en MeloraServer (solo trae `token`) -> se busca en la tabla del paso 3
8. Servidor: auth.getSession(api_key, token, api_sig)   -> { name, key, subscriber }
9. Se cifra y guarda `sk` + `name` + `subscriber` para ese user_id; estado = linked
10. Evento SSE `account.link_changed { provider: "lastfm", state: "linked" }` -> D-15
```

**El callback está atado a un estado firmado de un solo uso** (ADR-0006 §12, exigencia de §0.1). Como el protocolo **no ofrece `state`** [VERIFICADO-DOC, por ausencia] y el callback solo transporta `token`, el estado lo aporta Melora:

- Se persiste el **hash** del token, no el token (un volcado de base de datos no debe permitir completar una vinculación ajena).
- El callback acepta únicamente un token **existente, no consumido y con menos de 60 minutos**, y lo marca consumido **de forma atómica** (`UPDATE … WHERE state = 'pending' RETURNING`), igual de un solo uso que en Last.fm.
- Token desconocido, caducado o repetido ⇒ **respuesta genérica de error**, idéntica en los tres casos y en tiempo comparable. **Nunca** se crea una vinculación arbitraria y nunca se revela si el token existía.
- El callback **no devuelve datos de usuario al navegador**: muestra una página neutra de "puedes volver a Melora". El cliente obtiene el estado por la API autenticada o por SSE (D-15).
- Rate limiting **20/min por IP** (ADR-0006 §11) y registro de auditoría del intento **sin guardar la identidad de Last.fm** (ADR-0006 §13, D-85).
- Los tokens `pending` caducados se purgan con el scheduler; caducan a los 60 minutos aunque nunca se usen.

**Fallback sin callback (instancias en LAN, D-48).** Se implementa en v1 porque D-07 y D-48 admiten instancias sin URL pública estable y sin callback registrable, y sin él esas instancias se quedan **sin recomendaciones, sin mixes y sin scrobbling** (R9). El protocolo lo permite: una vez autorizado, *"the browser-based process is over"* [VERIFICADO-DOC, `/api/desktopauth`], y `auth.getSession` puede llamarse sin callback. Forma:

- La pantalla de vinculación ofrece **"Ya he autorizado en Last.fm"**, que dispara `auth.getSession` con el token pendiente de ese usuario.
- Además, sondeo acotado del servidor mientras el token esté vivo: **como máximo 1 intento/30 s durante 60 min**, en la clase P0 del presupuesto, y se detiene en cuanto el token caduca o la vinculación se completa. El error **14 (Unauthorized Token)** no es un fallo: significa que el usuario aún no ha autorizado.
- Ambos caminos convergen en el paso 8; el token sigue siendo de un solo uso, así que callback y fallback no pueden duplicar la vinculación.

**La URL de callback debe ser registrable por el admin de cada instancia** en su propia cuenta de API de Last.fm [VERIFICADO-DOC, `/api/webauth`]. Que Last.fm acepte un `cb` arbitrario distinto del registrado, o que preserve sus query params, es **[NO VERIFICADO]**; el diseño **no depende de ello**, porque no necesita transportar nada en el `cb`.

**Cada instancia registra su propia cuenta de API** (R9, D-51). **Prohibido** empaquetar una `api_key` o un `shared_secret` compartidos en el binario, el repositorio o la imagen de contenedor: rompería `security.md` y concentraría el rate limit por IP y el cap de datos de toda la base de usuarios.

**Ciclo de vida [VERIFICADO-DOC]:** el token dura 60 minutos y es de un solo uso; la `sk` **no caduca y no se refresca**. **No existe maquinaria de refresh y no debe escribirse ninguna.** El único evento de ciclo de vida es la revocación por el usuario en Last.fm, detectada *a posteriori* por el **error 9** (que revocar produzca el 9 es `[INFERENCIA]` hasta medir M14; las salidas, en ADR-0034 §6) (enmienda ADR-0034 / §6, 2026-10-30): se marca la vinculación como `auth_error`, se emite `account.link_changed { state: auth_error }` (ADR-0009), se detienen scrobbling y sync de ese usuario y se pide revinculación. **Un error 9 afecta a un usuario, nunca a la instancia**, y no dispara backoff global. Siguiendo ADR-0009, ese estado **avisa sin borrar datos**: el borrado solo ocurre con una desvinculación explícita (§8).

### 4. Scrobbling y now playing desde el servidor (D-43)

**Los clientes nunca hablan con Last.fm.** MeloraClient envía eventos de reproducción a MeloraServer; el módulo Playback & History (ADR-0003, módulo 9) decide si la escucha cuenta, **encolan las rutas** (`routes/listens.py`, `routes/library.py`) con funciones de `lastfm/`, en la misma transacción, y el worker entrega vía `ScrobbleSink`. `playback` y `library` no importan `lastfm` (enmienda ADR-0034 / §4, 2026-10-30).

**Reglas de scrobble [VERIFICADO-DOC, `/api/scrobbling`]**, aplicadas en el servidor y no como heurística propia:
1. La pista debe durar **más de 30 segundos**.
2. Debe haberse reproducido **al menos la mitad de su duración, o 4 minutos, lo que ocurra antes**.

Para poder aplicarlas, el cliente debe reportar **identidad de pista, duración real y tiempo efectivamente reproducido** —tiempo acumulado de reproducción, no posición final—, de modo que un `seek` no cuente como escucha. Last.fm no define «played»: el tiempo acumulado es **lectura de Melora**, no texto oficial (enmienda ADR-0034 / §9, 2026-10-30). El `timestamp` del scrobble es UNIX UTC del **inicio** de la reproducción.

**Outbox idempotente propio (resuelve el conflicto de D-43 con el protocolo).** Last.fm **no ofrece ninguna forma de idempotencia**: no hay clave de idempotencia, ni identificador de scrobble devuelto, ni consulta de un scrobble concreto [VERIFICADO-DOC, por ausencia]; que deduplique internamente `(artist, track, timestamp)` es **[NO VERIFICADO]** y **no se asume**. Por tanto **la idempotencia es responsabilidad exclusiva de MeloraServer**:

- Tabla `scrobble_outbox` (ADR-0004): `id`, `user_id`, `listen_id`, `artist`, `track`, `album?`, `duration_s?`, `timestamp_utc`, `state`, `attempts`, `next_attempt_at`, `claimed_at?`, `ignored_code?`, `drop_reason?`, `resolved_at?`, `created_at`. Sin identidad canónica ni `album_artist` (enmienda ADR-0034 / §3, 2026-10-30).
- **Clave única `UNIQUE (listen_id)`**: un evento repetido del cliente, un reintento de red o un reenvío tras reinicio no crean una segunda fila. Supera a `(user_id, identidad_canónica, timestamp_utc)`, que confundía dos escuchas legítimas en el mismo segundo (enmienda ADR-0034 / §3, 2026-10-30).
- Estados explícitos: `pending → sending → accepted | ignored(code) | unconfirmed | dropped`.
- **FIFO por usuario, orden `timestamp_utc, id`**: que los scrobbles cacheados vayan antes que los nuevos es un *should* de Last.fm [VERIFICADO-DOC]; mantenerlo y la columna son decisión de Melora `[PROPIA]` (enmienda ADR-0034 / §5, 2026-10-30). El outbox **no es un conjunto de reintentos independientes**. Entre usuarios no hay orden: el planificador alterna (§7).
- **Lotes de hasta 50** por petición [VERIFICADO-DOC, `0<=i<=49`], de un solo usuario.
- El estado se asigna **por fila casada por `timestamp`**, nunca por posición: la respuesta no viene en el orden enviado [MEDIDO M5]. Por fila decide el `code` de `ignoredMessage`; lo que no case, o unos contadores `accepted`/`ignored` incoherentes, queda `unconfirmed` (enmienda ADR-0034 / §5, 2026-10-30).
- **Persistencia que sobrevive a reinicios** [VERIFICADO-DOC]: está en PostgreSQL (D-55), no en memoria.

**Política ante timeout sin respuesta** (pregunta abierta §10.5 de la investigación; **resuelta por D-293.3**, en el sentido propuesto aquí) (enmienda ADR-0034 / D-293.3, 2026-10-30):
- Si el fallo ocurre **antes de que la petición se haya enviado completa** (conexión rechazada, DNS, TLS), es seguro reintentar: vuelve a `pending`.
- Si la petición **pudo llegar** (timeout de lectura tras enviar el cuerpo), el lote pasa a **`unconfirmed` y no se reenvía automáticamente**. Se prefiere **una posible pérdida a un duplicado permanente**: un scrobble duplicado ensucia el perfil público del usuario y **no se puede borrar por la API**, mientras que uno perdido es una omisión silenciosa en su historial de Last.fm. El historial propio de Melora, que es el que la UI muestra, no se ve afectado en ningún caso.
- El usuario puede reintentar manualmente los `unconfirmed` desde la tarjeta de Last.fm («N sin confirmar · Reintentar»), con un aviso explícito de que podría duplicar (enmienda ADR-0034 / D-293.5, 2026-10-30).

**Códigos `ignoredMessage` [VERIFICADO-DOC]:** 1 artista ignorado, 2 pista ignorada, 3 timestamp demasiado antiguo, 4 demasiado nuevo, 5 límite diario superado. Tratamiento: 1–4 y cualquier código desconocido son **terminales, no se reintentan** y quedan **sólo en los registros**, con el código y nunca el nombre (enmienda ADR-0034 / D-293.16, 2026-10-30); **5 vuelve a `pending` sin consumir intento y pausa todas las `pending` de ese usuario hasta el siguiente 00:00 UTC**, sin descartar nada; «día» no está definido por Last.fm (enmienda ADR-0034 / D-294.5, 2026-10-30). **Los umbrales de "too old"/"too new" y el valor del límite diario no están documentados [NO VERIFICADO] y no se inventan**: se descubren por observación del código 3/4/5 y se registran como métricas.

**Sin backfill histórico en v1.** Melora solo scrobblea reproducciones **propias, posteriores a la vinculación**. Importar un historial masivo chocaría de frente con los códigos 3 y 5, ambos no documentados, y con el presupuesto de §7. Queda fuera de alcance y se revisa solo si Last.fm publica esos umbrales.

**Now playing** [VERIFICADO-DOC]: `track.updateNowPlaying` se envía **al empezar** cada pista, es opcional pero recomendado, y **sus fallos no se reintentan nunca**. **La caducidad del estado no está documentada [NO VERIFICADO]**, así que **no se implementa ningún refresco periódico**: solo se envía en cada cambio de pista. Las **correcciones** que devuelva el servicio de now playing **no se usan como entrada de un scrobble** salvo aprobación explícita del usuario [VERIFICADO-DOC].

**Aislamiento (D-43, ADR-0002):** si Last.fm cae, la reproducción no se entera. El outbox absorbe la indisponibilidad y ninguna operación de playback espera a la red externa.

**Retención propia del outbox (D-84.6).** El outbox es `UserPrivateState` (ADR-0004 §2.1, frontera F6) y tiene **su propio reloj**. **No está acoplado a la retención de 30 días de la atribución de descargas (D-58, ADR-0005 §14)**: son tablas, parámetros y trabajos de purga distintos, ninguna fila de una referencia a la otra, y purgar una **no** borra ni prolonga la otra. Tampoco se acopla a la retención del historial de reproducción propio de Melora (UI-Q61), que es un tercer reloj: purgar el outbox nunca borra historial, y purgar historial nunca borra filas del outbox.

Valores iniciales **configurables por el admin**, propuestos y pendientes de confirmación del owner. Son presupuesto interno de Melora [SUPOSICIÓN], no límites de Last.fm:

| Parámetro | Valor inicial | Qué gobierna |
|---|---|---|
| `scrobble_enqueue_window_days` | **14** | Antigüedad máxima de `timestamp_utc` para que un evento de reproducción entre en el outbox o siga pendiente |
| `scrobble_terminal_retention_days` | **14**, sin validación frente a la ventana (enmienda ADR-0034 / §3, 2026-10-30) | Cuánto se conserva una fila terminal (`accepted`, `ignored`, `dropped`) desde `resolved_at` |
| `scrobble_max_attempts` | **10** | Intentos de envío con error transitorio antes de abandonar un lote |

Reglas:

1. **Scrobble entregado (`accepted`) e ignorado (`ignored(code)`).** Al pasar a terminal se fija `resolved_at` y la fila queda como **lápida mínima**: se conservan clave única, `state`, `ignored_code` y marcas de tiempo, y se vacían `artist`, `track`, `album` y `duration_s`. Se purga cuando `now > resolved_at + scrobble_terminal_retention_days`, salvo las 3 últimas `accepted` de cada usuario (D-294.6). **Motivo original, superado por `UNIQUE (listen_id)`:** borrar la fila reabriría la clave única, y un reenvío tardío del cliente crearía un duplicado permanente en Last.fm. Como un evento solo se admite si `now − timestamp_utc ≤ scrobble_enqueue_window_days`, y `resolved_at ≥ timestamp_utc`, cualquier reenvío admisible encuentra todavía su lápida. **Motivo vigente:** contar «N descartados» hasta los 14 días (D-293.6, D-294.7) y servir «Recently scrobbled» (D-293.8). Sin contadores previos a la purga: los códigos 1–4 sólo van a registros (enmienda ADR-0034 / §3, D-293.16, 2026-10-30).
2. **Eventos fuera de ventana.** Un evento de reproducción con `timestamp_utc` más antiguo que `scrobble_enqueue_window_days` (típicamente un cliente que estuvo mucho tiempo sin conexión) **no se encola**. Sí se registra en el historial propio de Melora. Es coherente con "sin backfill histórico" y evita chocar con el código 3.
3. **`unconfirmed`.** No es terminal: queda disponible para el **reintento manual** desde la tarjeta de Last.fm («N sin confirmar · Reintentar») (enmienda ADR-0034 / D-293.5, 2026-10-30) mientras `now − timestamp_utc ≤ scrobble_enqueue_window_days`. Pasado ese plazo pasa a `dropped` con `drop_reason = unconfirmed_expired` y sigue la regla 1. **Nunca** se reenvía automáticamente, tampoco al caducar.
4. **Abandono de un reintento.** Un `pending` pasa a `dropped` en el primero de estos dos casos:
   - `drop_reason = expired`: su `timestamp_utc` sale de la ventana de envío;
   - `drop_reason = retries_exhausted`: su lote acumula `scrobble_max_attempts` envíos fallidos por error transitorio (11 o 16). El 8 y la red después de conectar van a `unconfirmed` y no consumen este tope (enmienda ADR-0034 / D-294.4, D-293.3, 2026-10-30). El FIFO del usuario avanza al siguiente lote, para que un lote envenenado no bloquee la cola para siempre.

   **No consumen intentos**, porque no se ha intentado enviar nada: TLS caído (D-63) y cualquier otro `NOT_SENT` (enmienda ADR-0034 / §6, 2026-10-30), circuito abierto por 29, suspensión 26, credenciales de instancia inválidas (4/10), `auth_error` del usuario (9) y la pausa diaria del código 5. Durante esas indisponibilidades **solo actúa el límite de antigüedad**: una caída o una sesión revocada de más de 14 días descarta los scrobbles de ese periodo. Descartar por antigüedad es aplicar la retención, no borrar datos por error; sigue siendo cierto que un error 9 "avisa sin borrar" (§3), porque si el usuario revincula dentro de la ventana **con la misma cuenta**, lo pendiente se entrega. Con **otra** cuenta, `pending`, `sending` y `unconfirmed` pasan a `dropped(account_changed)`, no cuentan en «N descartados» de la cuenta nueva y quedan en los registros; «Recently scrobbled» se vacía y el historial de Melora no se toca (enmienda ADR-0034 / D-293.7, D-295.2, D-296, 2026-10-30).
5. **Purga.** Un trabajo del scheduler borra por lotes pequeños, sin bloquear el envío, las filas terminales vencidas y aplica las transiciones de las reglas 3 y 4. Es idempotente y reejecutable.
6. **Observabilidad de la retención** (métricas **agregadas por instancia**; ninguna métrica expone identidad de pista, y el detalle por usuario solo lo ve ese usuario en Ajustes):
   - `lastfm_scrobble_outbox_rows{state}`: filas por estado, incluidas las lápidas;
   - `lastfm_scrobble_outbox_oldest_pending_age_seconds`: la misma señal de §7. **Alerta al admin** cuando supera el 50 % de la ventana de envío, **antes** de que empiece a descartarse nada;
   - `lastfm_scrobble_outbox_dropped_total{reason}`, con `expired`, `retries_exhausted` y `unconfirmed_expired`;
   - `lastfm_scrobble_outbox_purged_total{state}`;
   - `lastfm_scrobble_outbox_retention_overdue_rows`: filas que ya deberían haberse purgado. Si se mantiene por encima de 0, la purga está rota; alerta al admin.

   En la tarjeta de Last.fm, sólo cuando hay algo que atender, el usuario ve «N sin confirmar · Reintentar» y «N descartados», en lenguaje no técnico y sólo de escuchas; un love abandonado queda en los registros (enmienda ADR-0034 / D-293.5, D-295.3, 2026-10-30).

### 5. Loved tracks bidireccionales (D-44)

**Melora → Last.fm.** Un *like* produce `track.love` y un *unlike* produce `track.unlove`, ambos POST firmados con `sk`, direccionados **por nombre de artista y de pista** porque el protocolo no admite identificadores [VERIFICADO-DOC]. Se envían sin `autocorrect`, con título visible y artista principal (D-293.15); lo enviado queda en `lastfm_love_sent`, y sólo se envía `unlove` si hay fila (D-294.1) (enmienda ADR-0034 / §7, 2026-10-30). Son escrituras interactivas (clase P1 de §7) con reintento acotado y backoff; no van al outbox de scrobbles, pero sí a una cola propia por usuario para no perderse ante un fallo transitorio.

**Last.fm → Melora: solo hay sondeo.** No existe webhook ni parámetro `from`/`since` en `user.getLovedTracks` [VERIFICADO-DOC, por ausencia]. Dos ritmos:

| Pasada | Qué hace | Coste | Frecuencia por defecto (configurable) |
|---|---|---|---|
| **Incremental** | Solo página 1, ordenada por fecha de amado; se para al llegar a `uts <= último_visto`. Detecta **loves nuevos** | 1 petición | Cada **60 min** para usuarios **activos** (sesión o reproducción en las últimas 24 h), con **jitter por usuario**. Los inactivos no se sondean |
| **Completo** | Paginación completa y **diff de conjuntos**. Única forma de detectar **unloves** | N peticiones | **Semanal** por usuario, en round-robin con cursor persistente, más **"Sincronizar ahora"** bajo demanda con cuota por usuario |
| **Importación inicial** | Paginación completa al vincular, como **job en segundo plano con progreso** (D-44), **escalonada y con paralelismo acotado** (ver abajo) | N peticiones | Una vez, al vincular |

Justificación de las frecuencias: son compatibles con D-64 (el conjunto completo es el dato de Last.fm con mayor justificación de persistencia, pero también el que más crece) y con D-67 (la pasada completa es la clase más sacrificable, P5). **Diario** se rechaza como valor por defecto por coste; el admin puede subirlo.

**Escalonado de importaciones iniciales (D-84.4, coherente con ADR-0014 §3.3.4).** Vincular la cuenta **no ejecuta la importación en línea**: deja al usuario con demanda de importación inicial con `not_before = ahora + jitter` en `[0, loved_initial_import_jitter]`, y desde ahí compite por turno.
- **Paralelismo acotado:** como mucho `loved_initial_import_concurrency` importaciones en fase de paginación en toda la instancia. Las demás esperan en cola; sus páginas se piden en P5 con el DRR por usuario de §7, nunca en FIFO global.
- **La resolución no necesita un escalonado aparte:** las pistas de cada importación entran en la clase `loved_bulk` del tope global de YouTube Music, cuyo DRR por usuario ya reparte entre importaciones simultáneas (ADR-0014 §3.3.2 y §3.3.5; ver "Resolución contra YouTube Music" más abajo).
- **Cruces masivos previstos, y todos pasan por la misma cola:** muchos usuarios vinculando a la vez (típicamente justo después de que el admin configure las credenciales de Last.fm de la instancia, el mismo disparador que ADR-0014 §3.3.4 lista para la readiness), y la reanudación de importaciones interrumpidas tras una parada de la integración (TLS de D-63, error 26, credenciales de instancia, circuito del 29) o tras restaurar o migrar la instancia. **Ninguno lanza todas las importaciones a la vez.**
- **Estado visible durante la espera:** la vinculación ya es `linked` (§3) y la importación figura como **en cola**, legible por la API (§13); no es un error ni una vinculación incompleta. Como la evaluación de readiness que dispara la primera sincronización es la de la **paginación completa** (ADR-0014 §3.3.5), el escalonado de la importación precede y se suma al de la primera generación de mixes; no lo sustituye.
- **Propuestas de arranque, no invariantes**, configurables por el admin y presupuesto interno de Melora [SUPOSICIÓN]: `loved_initial_import_jitter` **30 min** y `loved_initial_import_concurrency` **2**, del mismo orden que `initial_generation_jitter` y `mix_generation_concurrency` de ADR-0014 §12.

**Regla de seguridad del diff (obligatoria):** **solo una paginación completa y exitosa puede producir borrados**. Si falta cualquier página, si se agota el presupuesto a medio recorrido o si alguna petición falla, la pasada se descarta entera y **no se desmarca ningún like**. Una paginación parcial interpretada como conjunto completo borraría likes reales del usuario. Los trabajos largos se trocean por páginas con cursor persistente y ceden el turno entre páginas.

**Un loved pendiente de resolución nunca cuenta como unlove (D-84.4).** Paginar Last.fm y resolver contra YouTube Music son fases distintas con presupuestos distintos, y la lentitud de la segunda **no puede convertirse en un borrado**. Es la misma protección que la regla anterior, aplicada a la resolución:
1. **El diff se calcula sobre la instantánea de Last.fm, en espacio de descriptores** `(artist_key, title_key)` normalizados (§8; ADR-0014 §3.3.5), **nunca sobre el subconjunto ya resuelto a `track_id`**. Un ítem que aparece en la paginación **está presente**, tanto si está resuelto como si está `pending_resolution`, en "Needs your pick" o sin match.
2. **Solo es unlove** un descriptor que figuraba en la **instantánea completa anterior** y **falta** en la nueva, también completa. La importación inicial no tiene instantánea anterior y, por tanto, **nunca desmarca nada**.
3. **Ausencia de resolución ≠ ausencia remota.** Que un ítem no tenga todavía `track_id`, o que su resolución esté aplazada por tope agotado, cuota agotada o breaker abierto, **no autoriza a desmarcar ningún like local**, ni el de ese ítem ni ningún otro con el que pudiera coincidir una vez resuelto.
4. Un unlove remoto sobre un ítem **pendiente** solo retira ese ítem y su demanda de resolución: no había like que borrar.
5. **Resolución tardía.** Cuando una resolución termina, aplica `liked = true` solo si, **en la misma transacción**, el descriptor sigue en la instantánea vigente y la vinculación sigue activa. Si no, la identidad resuelta se conserva en el catálogo global (ADR-0014 §3.3.3, pasa a coste R0), pero **no toca los likes del usuario**.
6. **Test de regresión obligatorio:** una pasada completa y exitosa ejecutada con ítems en `pending_resolution`, con el tope agotado o con el breaker abierto, **no modifica ningún like** salvo los de descriptores realmente ausentes según la regla 2.
7. **Qué significa `lastfm.loved_sync.completed` con pistas pendientes (D-84.4).** El evento se emite al terminar la **paginación y el diff** de una pasada, e incluye `pending_resolution_count`. Si es mayor que cero, la sincronización **no puede comunicarse como completa**: la interfaz indica que quedan N pistas por resolver, sin tratarlo como error. Cuando se resuelve la última pendiente se vuelve a emitir el mismo evento con `pending_resolution_count = 0`, sin necesidad de un tipo de evento nuevo. Las pistas que terminan en `NEEDS_PICK` o `FAILED` salen del contador de pendientes y se cuentan aparte, porque ya no esperan turno sino una acción del usuario.

**El `limit` máximo de `user.getLovedTracks` no está documentado [NO VERIFICADO]** (solo "defaults to 50"): se parte de 50, se sube de forma conservadora solo si se observa que valores mayores funcionan, y nunca se codifica un máximo como si fuera oficial.

**Anti-bucles (D-44).** Estado de sincronización por `(user_id, identidad_canónica)`: `local_state`, `last_known_remote_state`, `last_synced_at`, `origin` del último cambio (`local` | `lastfm`) y `revision`. Reglas:
1. Un cambio aplicado **por** la sincronización se escribe con `origin = lastfm` y actualiza `last_known_remote_state` **en la misma transacción**: nunca re-emite un `track.love`/`unlove` de vuelta.
2. Solo se envía a Last.fm cuando `local_state != last_known_remote_state`.
3. Conflicto entre un cambio local y uno remoto sobre la misma pista: gana el **más reciente por timestamp**; si los timestamps son indistinguibles, **gana `loved`** (nunca se pierde un like en silencio).
4. `track.love`/`unlove` se direccionan por nombre, lo que es una **fuente estructural de desajuste** (R6): si Last.fm no refleja el cambio en la siguiente pasada, se registra como desajuste observable en Ajustes, no se reintenta en bucle.

**Loved tracks que no están en el catálogo (D-44):** resolver identidad → candidatos en YouTube Music → matching de ADR-0001 → guardar metadatos y artwork → `liked = true`, **sin descargar audio**. Confianza insuficiente ⇒ **"Needs your pick"** sin job de descarga asociado (ADR-0005 §10, tensión §0.1-2). **Nunca** se asocia en silencio un loved track a una canción dudosa. Los errores individuales no bloquean el resto de la importación.

**Resolución contra YouTube Music: consume el tope global de ADR-0014 (D-84.4).** El paso "candidatos en YouTube Music" es una resolución de red (etapa R3 de ADR-0001 §5) y **consume el tope por instancia `ytm_background_resolutions_per_hour`** definido en ADR-0014 §3.3.1, con su reserva atómica en PostgreSQL **antes** de salir a la red y la misma garantía con uno o varios `melora-worker`. **No existe un presupuesto propio de loved tracks**, ni un atajo para la importación:
- **Clases (ADR-0014 §3.3.2 y §3.3.5):** los loves nuevos detectados por la pasada incremental resuelven en **`loved_incremental`**; la importación inicial, la pasada completa y "Sincronizar ahora", en **`loved_bulk`**, con su suelo antiinanición `loved_bulk_resolution_min_share`.
- **Mismo reparto equitativo por usuario:** dentro de cada clase, DRR por `user_id` con cuota de ~`1/N` del presupuesto de la clase por ventana, *work-conserving*, nunca FIFO global. La importación de 20 000 loved de un usuario no bloquea la de otro ni los mixes de la instancia.
- **Solo R3 consume:** R0 (`ExternalIdentity` conocida) y R2 (catálogo local) cuestan cero. Un `fallo_transitorio` sí consume su unidad (ADR-0014 §3.3.1) y el ítem vuelve a `pending_resolution`; **nunca** se convierte en `no_match` (ADR-0001 §5).
- **Presupuestos separados:** paginar `user.getLovedTracks` gasta presupuesto de Last.fm (P3/P5, §7); resolver gasta el tope de YouTube Music. Agotar uno no consume el otro.
- **La dirección Melora → Last.fm no resuelve:** `track.love`/`unlove` parten de una identidad ya canónica y no consumen este tope.
- Ante `RateLimited` de YouTube Music se aplica el breaker de fondo de ADR-0014 §3.3.1, y la contrapresión de ADR-0014 §3.3.6.

**Estado `pending_resolution` (D-84.4, ADR-0014 §3.3.5–§3.3.6).** Cada ítem de la instantánea remota termina en uno de: `resolved(track_id)` (like aplicado), `needs_pick`, `no_match` o **`pending_resolution`**.
- **`pending_resolution` significa "aún no le ha llegado el turno"**: tope global agotado, cuota del usuario en su clase agotada, breaker abierto o simplemente en cola. **No es `FAILED`**, porque no ha fallado nada, **ni `NEEDS_PICK`**, porque no hay ambigüedad que decidir. No ofrece "Try again" ni "Choose version".
- Se reintenta en turnos posteriores **sin consumir intentos**, porque esperar turno no es intentar. **Nunca** se marca como like con un match dudoso, **nunca** crea un pick ni un `DownloadJob`, **nunca** bloquea un slot del worker esperando presupuesto y **nunca** se descarta por falta de presupuesto.
- Sale del estado solo al resolverse, al pasar a `needs_pick` o `no_match`, al desaparecer de una instantánea completa (regla 4 del diff) o al desvincular o borrar el usuario.
- Se guarda junto a la instantánea, por `(user_id, artist_key, title_key)`, y **no** en el estado anti-bucles, que exige identidad canónica. Al desvincular o borrar el usuario (§10), sus ítems pendientes y su demanda en `loved_incremental`/`loved_bulk` se eliminan con el resto del estado de sincronización; una unidad ya reservada no se devuelve y su resultado se descarta sin tocar likes.
- Observabilidad **agregada por instancia**, sin identidad de pista ni `user_id`: `lastfm_loved_pending_resolution_items` y `lastfm_loved_oldest_pending_resolution_age_seconds`, que complementan la profundidad de cola por clase de ADR-0014 §3.3.6.

**Progreso y final de la sincronización.** Progreso por SSE: `lastfm.loved_sync.progress` y `lastfm.loved_sync.completed` (ADR-0009). Semántica:
- `lastfm.loved_sync.completed` marca el fin de la **paginación y el diff** de esa pasada: el dato de Last.fm está completo. **No** marca el fin de la resolución. Su `summary` incluye siempre `resolved`, `needs_pick`, `no_match`, `pending_resolution` y `resolution_complete`.
- **Con `pending_resolution > 0`, `resolution_complete = false` y ni la API ni la UI pueden comunicarlo como sincronización completa.** Se presenta como sincronizado con Last.fm con N canciones todavía pendientes de añadir a la biblioteca, sin lenguaje de error.
- Cuando el último ítem pendiente de ese `sync_id` sale del estado, se emite de nuevo `lastfm.loved_sync.completed` con el **mismo `sync_id`** y el resumen final con `resolution_complete = true`. Es estado, no delta (ADR-0009): el cliente se queda con el último.
- Una pasada descartada por la regla de seguridad del diff **no emite `completed`**: no ha terminado; se reintenta en su siguiente turno.
- El recuento de pendientes y `resolution_complete` también se leen por la API (§13), porque nada puede viajar solo por el canal.

### 6. Last.fm es proveedor de señales, no de mixes

**No existe endpoint de recomendaciones personalizadas en la API pública** [VERIFICADO-DOC]: `user.getRecommendedArtists` devuelve 404 y no aparece en el índice de métodos; ningún método `user.*` devuelve recomendaciones.

Por tanto, y de forma explícita:

- `LastFmRecommendationProvider` implementa el contrato de **señales** de ADR-0002 §2.4: `getTopArtists`, `getTopTracks`, `getLovedTracks`, `getSimilarArtists`, `getArtistTags`, `getRecentScrobbles` (enmienda ADR-0035, 2026-10-31: sin `getSimilarTracks` ni etiquetas por usuario). **Nunca** una operación del tipo "dame un mix".
- **Toda la generación de mixes y recomendaciones es de Melora y se decide en ADR-0014.** Este ADR no fija estrategias, ni tamaños de mix, ni umbrales de cobertura: solo garantiza que las señales llegan, con qué granularidad, con qué frescura y con qué coste.
- **Vincular Last.fm no "trae recomendaciones"**: habilita la materia prima. La UI no debe prometer otra cosa (D-14).
- **Casi todas las lecturas de señales no requieren `sk`** [VERIFICADO-DOC]: bastan `api_key` y el `user` obtenido de `auth.getSession`. La `sk` solo es imprescindible para escrituras. Esto permite que el cliente de lectura sea más simple y que un fallo de sesión de un usuario no corte las señales de otro.
- **Último eslabón caro (R5):** Last.fm devuelve **nombres**, no identificadores reproducibles, y **nunca** un ID de YouTube Music. Cada candidato debe pasar por el matching de ADR-0001 y D-33, con su coste, su latencia y su "Needs your pick". **ADR-0014 debe dimensionar ese coste**; aquí solo queda registrado como la mayor fragilidad del pipeline.
- **Usuario vinculado sin señales suficientes**: estado `warming` de **D-49** (vocabulario de ADR-0009 §8), con `personalization.status_changed` (ADR-0009). **Prohibido fabricar mixes de relleno.**

### 7. API Budget Manager centralizado por instancia (D-67)

**Por qué centralizado:** el error 29 es **por IP** [VERIFICADO-DOC] y la suspensión (error 26) es **por cuenta/aplicación**; en Melora todos los usuarios comparten IP y `api_key`, luego comparten ambos límites. Un presupuesto por usuario sería inútil.

**Qué consume presupuesto:** toda petición a `ws.audioscrobbler.com`, **incluidas las lecturas sin `sk`**, que son la mayoría del volumen. **No consume**: lo servido desde caché local, ni la navegación del usuario a `last.fm/api/auth/…` (la hace su navegador desde su IP).

**Reparto obligatorio (D-67): 20 % reservado a acciones interactivas y 80 % al trabajo de fondo.** Aplicación en M23: ADR-0035 punto 6. Aplazado a M23, cuando haya tráfico de fondo que compita; en M22, freno común (enmienda ADR-0034 / D-295.1, 2026-10-30).

| Clase | Tráfico | Bolsa |
|---|---|---|
| **P0** | `auth.getToken`, `auth.getSession` | Interactiva (20 %) |
| **P1** | `track.love`, `track.unlove`, `track.updateNowPlaying` | Interactiva (20 %) |
| **P2** | `track.scrobble` (lotes de 50, FIFO por usuario) | Fondo (80 %), máxima prioridad dentro de él |
| **P3** | `user.getLovedTracks` página 1 (incremental) | Fondo |
| **P4** | `user.getTop*`, `user.getRecentTracks` página 1 con ventana, `user.getWeeklyTrackChart`, `artist.*`, `tag.*`, `chart.*`, `geo.*` (ADR-0035) | Fondo |
| **P5** | Paginación completa de loved, lecturas históricas | Fondo, primera en sacrificarse |

**Equidad entre usuarios dentro del fondo (D-67).** En M22, un lote por turno y usuario con cursor sobre `user_id`, sin tabla; lo que sigue queda aplazado a M23 (enmienda ADR-0034 / D-295.1, 2026-10-30). El 80 % se reparte con equidad: cola jerárquica por clase y, **dentro de cada clase, round-robin ponderado por `user_id`**, con cuota por usuario y ventana en las clases batch. **Nunca FIFO global puro**: un usuario con 20 000 loved tracks monopolizaría la instancia. Se reutiliza el mismo concepto de equidad ya aprobado en ADR-0005 §5 para la cola de descargas (D-56), con su reloj virtual por usuario; **nadie puede consumir el fondo indefinidamente**. La regeneración recorre usuarios **con cursor y jitter**; **prohibido** un cron que dispare a todos los usuarios a la misma hora.

**Ritmo: adaptación dinámica a lo observado, sin cifras inventadas.** La documentación **no publica ningún límite numérico, ninguna ventana, ningún `Retry-After` ni cabeceras de cuota [NO VERIFICADO]**; la cifra de "5 req/s en 5 minutos" que circula por internet **no es oficial y no se codifica**. Lo único verbatim es *"Be reasonable"* y que se suspende a quien hace *"several calls per second"* de forma continuada [VERIFICADO-DOC]. En consecuencia:

- **Aplazado a M23; en M22, freno común: en el worker una petición cada vez con intervalo mínimo configurable, por defecto 1 s, más el disyuntor del 29** (enmienda ADR-0034 / D-295.1, 2026-10-30). Controlador **adaptativo tipo AIMD** sobre un token bucket: arranca deliberadamente por debajo de "several calls per second", **aumenta de forma aditiva** mientras no haya errores y **reduce de forma multiplicativa** ante un 29. El valor sostenido es **estado observado en runtime**, no una constante que afirme conocer el límite de Last.fm.
- Los valores de arranque, la concurrencia máxima y los timeouts son **configuración del admin con defaults conservadores**, y se documentan como **presupuesto interno de Melora [SUPOSICIÓN]**, nunca como límite publicado por Last.fm.
- **Prohibido eludir el límite** (ToS 4.4): nada de varias `api_key`, proxies rotatorios ni reparto por IP. Queda escrito aquí para cerrar la puerta a "soluciones" futuras.
- **No golpear la API en la carga de pantalla** (recomendación oficial explícita): Home, mixes y biblioteca leen de caché; el refresco es trabajo de fondo planificado.

**Reacción a los errores:**

| Error | Reacción |
|---|---|
| **29 (rate limit)** | *Circuit breaker* **global de instancia**: se **detiene o reduce el fondo** (P2–P5), **se preserva lo interactivo** (P0/P1) contra la reserva del 20 %, se baja la concurrencia y se aplica **backoff exponencial con jitter**. La tasa nominal solo se recupera tras una racha de peticiones correctas. Cada 29 se contabiliza y se expone al admin. **En M22, con el 29 abierto:** auth pasa, scrobbles y loves esperan en su cola sin consumir intentos, Now Playing se descarta (enmienda ADR-0034 / §2, 2026-10-30) |
| **11 / 16 (indisponibilidad)** | Backoff exponencial con jitter y límite de intentos. **No** baja la tasa nominal |
| **8** | En `track.scrobble`, `unconfirmed` sin reenvío; en love y unlove, reintento (enmienda ADR-0034 / D-294.4, 2026-10-30) |
| **26 (API key suspended)** | **Parada total** de la integración, estado "Suspendida" en Administración y alerta al admin. **No se reintenta automáticamente**: requiere intervención humana con Last.fm |
| **13 (firma inválida)** | No se reintenta. Sonda `auth.getToken`: bien, lote `dropped(rejected)` y alerta; 13, parada de instancia, filas en `pending` (enmienda ADR-0034 / §6, 2026-10-30) |
| **10** | Fallo de **instancia** (credenciales), estado `auth_error` en Administración |
| **4** | **Depende del método** (enmienda ADR-0034 / §6, 2026-10-30): en `auth.*`, como en M21; con `sk`, pausa de ese usuario con backoff, registro de error y **sin** `auth_error` hasta M14 |
| **9** | Fallo de **un usuario** (sesión revocada): §3. No dispara backoff global. `[INFERENCIA]` hasta M14 (enmienda ADR-0034 / §6, 2026-10-30) |
| **2, 3, 5, 6, 7, 15, 27, otro entero, HTTP 400** | Scrobble: `dropped(rejected)`. Love y unlove: se borra de la cola, con registro (enmienda ADR-0034 / §6, 2026-10-30) |
| `track.updateNowPlaying` | **Nunca** se reintenta [VERIFICADO-DOC] |

Tabla completa, vinculante en M22, por señal y método: ADR-0034 §6 (enmienda ADR-0034 / §6, 2026-10-30).

**Al agotarse el presupuesto:** P0 se sirve contra la reserva y, si también está agotada, devuelve un error inmediato y claro al usuario —**no se encola indefinidamente una acción interactiva**—; love y unlove **no devuelven error al usuario: van a su cola** (§5), y Now Playing se descarta (enmienda ADR-0034 / §2, §7, 2026-10-30); P2 **encola, nunca descarta por presupuesto** (solo la retención propia del outbox de §4 puede abandonar un scrobble); P3–P5 se aplazan y **se sirve la caché aunque esté vencida**, con la fecha del último cálculo en la UI, nunca un vacío ni un error. El detalle técnico se avisa **solo al admin**.

**Observabilidad mínima:** peticiones por clase y por usuario, tasa de 29/26, profundidad de cada cola, antigüedad del scrobble pendiente más viejo, métricas de retención del outbox (§4) y bytes de caché (§8).

### 8. Presupuesto de datos y caché (D-64)

**Tres categorías, siempre distinguidas** cuando los términos lo permitan:

| Categoría | Ejemplos | ¿Cuenta para el presupuesto? |
|---|---|---|
| **A. Datos procedentes de Last.fm** ("Last.fm Data": *"any data, images, text, content or other information or materials made available to You by Last.fm through the API"* [VERIFICADO-DOC]) | top artists/tracks/albums/tags, loved tracks remotos, scrobbles remotos, similares con su `match`, tags de artista, charts, `name` y `subscriber` | **Sí** |
| **B. Estado interno de Melora** | identidad canónica, historial de reproducción propio, outbox construido desde reproducciones locales, estado de sincronización expresado en identificadores propios, likes de la biblioteca privada | **No** |
| **C. Resultados derivados por el motor de Melora** | perfiles de gusto agregados, puntuaciones, mixes generados (ADR-0014) | **No**, mientras no incorporen literalmente campos de Last.fm |

**Advertencia de frontera:** en cuanto un campo se copia **literalmente** de una respuesta de Last.fm (el nombre exacto tal y como lo devuelve la API, su `url`, su `mbid`), vuelve a ser categoría A. **Ante la duda, se cuenta como A.** Esta distinción es **[SUPOSICIÓN]** razonada: el ToS no separa explícitamente las tres categorías.

**Equivalencia con la clasificación general (D-84, ADR-0004 §2.1).** Esta tabla es el caso particular de Last.fm de la clasificación de primer nivel del sistema, y se mantiene con su nomenclatura porque su criterio es contractual (qué cuenta para el cap):
- **A = `ExternalProviderData`** procedente de Last.fm, por usuario (loved tracks remotos, `name`, `subscriber`, perfil) o compartido (similares, tags, charts).
- **B = `UserPrivateState`** (historial propio, outbox, estado de sincronización y likes), **salvo la identidad canónica**, que en ADR-0004 §2.1 es `DerivedMeloraData` compartido. Se lista aquí solo porque tampoco cuenta para el cap.
- **C = `DerivedMeloraData` por usuario.**
- La `session_key` no aparece en la tabla porque no es dato de catálogo ni de señal: es `UserPrivateState` con tratamiento de secreto (ADR-0004 §2.1, frontera F7).

**Presupuesto (D-64): objetivo interno conservador de 50 MB por instancia**, frente al tope externo de **100 MB** de ToS 4.3.4 [VERIFICADO-DOC]. Lectura conservadora, y la que se implementa: **el cap es por instancia**, agregando a todos sus usuarios, porque el licenciatario es el admin que registra la cuenta de API [SUPOSICIÓN sobre texto verificado; el ToS no lo dice explícitamente].

- **40 MB**: aviso al admin y purga LRU.
- **50 MB (tope interno duro, D-64; precisado el 2026-09-16)**: limpieza, desalojo y **se rechaza el crecimiento de la caché**; purga agresiva; el fondo (P4/P5) deja de generar caché nueva de baja prioridad.
- **100 MB (techo externo, nunca alcanzado por diseño)**: se deja de persistir **nada** nuevo de categoría A; se sigue sirviendo desde memoria o red sin guardar.
- **Contador de bytes real, no estimado**, etiquetado por categoría y por `user_id`, con métrica visible en Administración.
- **Cuota derivada por usuario** para la parte personal (`presupuesto_perfil / n_usuarios_vinculados`), recalculada al alta y a la baja.
- **Respetar las cabeceras HTTP de caché de Last.fm** es **obligación contractual** [VERIFICADO-DOC, 4.3.4: *"suitable caching in accordance with the HTTP headers sent"*], no una optimización: se aplica **la más restrictiva** entre la cabecera y el TTL propio.

**Minimización de la persistencia (D-64), por dato:**

| Dato de Last.fm | Política |
|---|---|
| **Similar artists** | Top-N acotado por artista, solo `(nombre, match)`. TTL corto + LRU estricto. **Primer candidato a purga.** Recuperación **bajo demanda** |
| **Tags** (de usuario y de artista) | Top-N, solo `(nombre, peso)`. TTL corto |
| **Top artists / tracks / albums** | Top-N acotado y **solo 2–3 `period`**, no los 6 disponibles. Solo nombre normalizado + playcount + mbid. TTL corto |
| **Loved tracks** | **Se persisten**, porque sin el conjunto completo no se detectan unloves (§5). Solo `(artista, pista, uts)` normalizados. Es el dato con mayor justificación de persistencia |
| **Scrobbles remotos** (`user.getRecentTracks`) | **No se persiste el historial crudo.** Se consume en streaming para calcular agregados y se descarta. Melora ya tiene su propio historial, que es categoría B |
| **Charts globales, `tag.getTopTracks`** | TTL corto, regenerables; sin persistencia a largo plazo |
| **Imágenes, bios, wikis, urls redundantes** | **No se persisten nunca.** Las imágenes de Last.fm **tampoco se usan, ni por URL** (ToS 5.1.8) (enmienda ADR-0034 / D-294.8, 2026-10-30). Lo demás, si hace falta visualmente, se referencia en tiempo de render |
| **`name`, `subscriber`** | Se persisten (mínimos y necesarios) y cuentan para el presupuesto; se borran al desvincular |

**Separación física obligatoria** entre la caché **personal** (por usuario, privada, borrable con el usuario) y la caché **compartida no personal** (similares y tags por artista, de la instancia). Sin esa separación no se puede desvincular a un usuario sin destruir la caché común, ni borrar un usuario sin tocar datos de instancia.

**Tensión reconocida (R11):** con muchos usuarios y muchos artistas semilla, la caché de similares puede convertirse en el **techo real de escalado** de los mixes antes que el rate limit. Menos caché implica más llamadas, y el presupuesto de §7 es finito. **ADR-0014 debe diseñar la generación de mixes sabiendo que la caché es escasa por decisión.**

**Si la interpretación oficial cambia** (Last.fm actualiza el cap "from time to time"), **se adapta el presupuesto sin cambiar el dominio**: el presupuesto es un parámetro de la capa de caché, no una propiedad del modelo.

### 9. Atribución provisional (D-65, D-50)

**Situación, documentada expresamente:** el ToS 2.7 exige usar uno de los botones *"powered by AudioScrobbler"* de `http://www.last.fm/resources` [VERIFICADO-DOC], pero **esa página devuelve HTTP 404** [OBSERVADO 2026-09-12] y **no existe hoy publicado ningún kit de marca, botón, logo ni norma de uso** [NO VERIFICADO]. La obligación literal **no se puede cumplir con lo publicado**, por causa externa.

**Se aprueba (D-65) y se implementa:**
1. **Enlaces de retorno usando las URLs que entrega la propia API.** En cualquier pantalla que muestre información de artista, álbum o pista **procedente de Last.fm**, se enlaza a su página de catálogo usando el campo `url` de la respuesta, **no una URL construida a mano** (evita enlaces rotos por normalización). En la pantalla de cuenta vinculada se enlaza al perfil del usuario con la URL que entrega la API.
2. **Crédito textual visible**, redactado por Melora, **neutro**, que se limite a indicar el origen de los datos y enlace a Last.fm: en **Ajustes → Cuentas vinculadas → Last.fm** (mínimo obligatorio) y **donde haga falta en personalización**: pantallas de mixes y recomendaciones cuyo contenido derive de datos de Last.fm.
3. **No se inventa ni se recrea un logo.** No se usa el logotipo ni el wordmark de Last.fm ni de AudioScrobbler, ni se copian frases legales o de marca. Son marcas de su titular y sus condiciones de uso no están publicadas en el ToS consultado.
4. **Hueco reservado en el diseño** para el activo oficial. **Si Last.fm publica un activo oficial, se sustituye** el crédito provisional sin rehacer las pantallas.
5. **Incumplimiento conocido y de causa externa**, registrado aquí y en `lastfm.md` §11.4: el botón de 2.7 no se muestra porque el recurso no existe. No es un olvido.

**Acción abierta del owner**: confirmar por escrito con Last.fm si el requisito del botón sigue vigente, qué activo debe usarse hoy y si la atribución textual con enlaces de retorno es aceptable como sustituto. La respuesta se archiva con fecha en `lastfm.md` §11.4 y puede modificar este apartado sin tocar el resto del ADR.

### 10. Desvinculación honesta y borrado de datos (D-66, D-15, D-24, ToS 9.3)

**La UI distingue dos acciones que no son la misma (D-66):**

| Acción | Qué hace | Quién la ejecuta |
|---|---|---|
| **"Desvincular Last.fm de Melora"** | Borra la sesión y los datos en **esta instancia** | MeloraServer |
| **"Revocar el acceso en Last.fm"** | Retira el permiso concedido a la aplicación, **en Last.fm** | El usuario, en los ajustes de aplicaciones de su cuenta |

**Desvincular en Melora NO revoca la sesión en Last.fm**: la API **no ofrece ningún método de revocación** [VERIFICADO-DOC, por ausencia]. Por tanto **está prohibido mostrar "Access revoked", "Acceso revocado" o cualquier texto equivalente** cuando lo único que ha ocurrido es que Melora ha borrado su copia local. La pantalla explica exactamente eso y **ofrece el enlace** para gestionar o revocar aplicaciones en Last.fm.

**Al desvincular (D-66, D-15):**
1. **Borrado inmediato e irreversible de la `session_key`**: se borra el valor, no se "marca inactivo"; se purgan también las copias en memoria.
2. Borrado de `lastfm_username`, `subscriber` y de cualquier token de vinculación pendiente de ese usuario.
3. Borrado de **todos** los datos derivados de Last.fm de ese usuario: caché de perfil de gusto, loved tracks importados, estado de sincronización y señales de recomendación alimentadas por Last.fm — es decir, **lo que el ToS 9.3 y la privacidad obligan a borrar**.
4. **Desactivación del scrobbling y de la sincronización de loved** para ese usuario.
5. **Purga de la cola de escritura pendiente.** Antes de confirmar, la UI **informa de cuántos scrobbles se descartarán**, sólo escuchas. **Sin envío final**, que queda superado (enmienda ADR-0034 / D-293.11, D-295.3, 2026-10-30). Se borran **todas** las filas del outbox de ese usuario en cualquier estado, `unconfirmed` y lápidas terminales incluidas (§4), y su cola de `track.love`/`unlove`. Borrar las lápidas no reabre el riesgo de duplicado: sin vinculación no se encola nada, y tras una revinculación solo se scrobblean reproducciones posteriores a ella (§4, sin backfill).
6. **Invalidación de las recomendaciones y mixes dependientes** (`personalization.invalidated`, `personalization.status_changed { not_linked }`), y **refresco reactivo del cliente sin reiniciar la app** (D-15) vía `account.link_changed { state: unlinked }` (ADR-0009). (enmendado 2026-12-12, ver final)
7. **La caché compartida no personal** (similares y tags por artista) **no se toca**: no contiene datos de ese usuario y la instancia sigue siendo licenciataria. Por eso §8 exige separarlas físicamente.
8. Los **likes de la biblioteca privada de Melora no se borran** al desvincular: son estado propio (categoría B). Dejan de sincronizarse, y la UI lo dice.

**Al borrar un usuario (D-24):** todo lo anterior, ejecutado de forma **transaccional** dentro del borrado de cuenta, de modo que no pueda quedar una `sk` huérfana si falla un paso posterior. No se toca la caché compartida ni el catálogo global (invariante de deduplicación). Además, para el outbox y las escrituras pendientes (D-84.9):
- **Se eliminan todas las filas de `scrobble_outbox` del usuario**, pendientes y entregadas, en cualquier estado (`pending`, `sending`, `unconfirmed`, `accepted`, `ignored`, `dropped`), **con independencia de cualquier retención** de §4, que deja de aplicarse a ese usuario. Lo mismo vale para su cola de `track.love`/`unlove`.
- **Se desactiva todo envío pendiente**: la vinculación queda desactivada en la misma transacción, antes de borrar la `sk`. **No se ofrece envío final** (tampoco al desvincular, enmienda ADR-0034 / D-293.11, 2026-10-30) y no se planifica ningún trabajo nuevo de ese usuario en el API Budget Manager. Su estado de equidad por usuario de §7 se borra con él.
- **Lote en vuelo.** Una petición HTTP ya enviada no puede retirarse. Cuando el worker procese su resultado, el `UPDATE` de ese lote afectará a 0 filas: el resultado se descarta, **no se reintenta y no se reinserta nada**. La construcción de cada lote verifica dentro de su transacción de reclamación que la vinculación sigue activa.
- El borrado **no deja referencias colgantes**: ni filas del outbox, ni trabajos planificados, ni contadores por `user_id` que apunten al usuario eliminado. Las métricas agregadas de §4 no lo identifican.

**Fin de la integración de la instancia (ToS 9.3, [VERIFICADO-DOC]: *"delete all Last.fm Data in Your possession or control"*).** Existe una operación de administración real, **"Purgar todos los datos de Last.fm"**, que borra las cachés personales de todos los usuarios, la caché compartida, todas las `sk`, la `api_key` y el `shared_secret`. **Debe existir como función, no solo documentarse.** Se ejecuta manualmente y se **sugiere automáticamente** al desconfigurar las credenciales o tras un error 26 permanente. (enmendado 2026-12-12, ver final)

**Precisión de trazabilidad honesta:** 9.3 se dispara con la terminación del acuerdo entre **la instancia** y Last.fm. **El ToS no regula explícitamente el desvinculado de un usuario individual ni el borrado de un usuario de Melora [NO VERIFICADO]**; esas obligaciones vienen de D-15, D-24, la cláusula 2.8 de privacidad y la invariante del proyecto. El resultado es el mismo, pero no se atribuye a Last.fm una exigencia que es nuestra.

**Seguridad del borrado:** se registra el **evento** de purga (quién, cuándo, qué categorías, cuántos registros), **nunca los datos borrados y jamás la `sk`**. Test de regresión obligatorio que verifique que la `sk` no aparece en logs, trazas, mensajes de error ni respuestas de API. El borrado es **idempotente y reejecutable**.

### 11. Modos de fallo y degradación

**Regla dura: la indisponibilidad de Last.fm nunca degrada otra capacidad** (ADR-0002 §6, ADR-0003 fronteras). Cuadro exacto:

| Escenario | Qué se apaga | Qué sigue funcionando |
|---|---|---|
| **Instancia sin credenciales de Last.fm configuradas** | Vinculación, recomendaciones, mixes, scrobbling y sync de loved para **todos** los usuarios (R9) | Todo lo demás |
| **HTTPS/TLS falla (D-63)** | **Toda** la integración: no se envía ni una petición | Catálogo, búsqueda, reproducción, descargas, playlists, biblioteca, importación de Spotify. Los scrobbles se acumulan en el outbox |
| **Error 26 (API key suspendida)** | Toda la integración, con alerta al admin y sin reintento automático | Ídem |
| **Error 29 (rate limit)** | Se detiene o reduce el **fondo**; lo **interactivo** se preserva contra la reserva del 20 % | Ídem, con mixes servidos desde caché y su fecha |
| **Errores 8/11/16 (Last.fm caído)** | Nada permanente: reintento con backoff; se sirve caché vencida | Ídem |
| **Error 9 (sesión revocada por el usuario)** | Scrobbling, sync de loved y señales **de ese usuario**; estado `auth_error` y aviso de revinculación, **sin borrar datos** | Todo lo de los demás usuarios y todo lo demás de ese usuario |
| **Usuario sin Last.fm vinculado** | Recomendaciones y mixes **no disponibles** para él (D-14): no hay fallback solo-local | Biblioteca, búsqueda, reproducción, playlists, descargas |
| **Usuario vinculado sin señales suficientes** | Mixes; estado **`warming_up`** (D-49), con contenido no presentado como personalizado y **sin mixes de relleno** | Todo lo demás |

En todos los casos: **prohibido el fallo silencioso** y prohibido devolver una lista vacía como si fuera un resultado (ADR-0002 §4, ADR-0011 §2). El detalle técnico va al admin; al usuario se le informa en lenguaje no técnico y **solo** cuando afecta a algo que ha pedido.

### 12. Uso no comercial (D-51) y adaptador desconectable

Melora v1 es **self-hosted, personal y no comercial** [ToS 3.1 VERIFICADO-DOC: *"solely for non-commercial purposes"*]. Se convierten en requisitos de arquitectura:

1. **Cada instancia registra su propia cuenta de API**, a nombre de su administrador, que es el licenciatario del ToS.
2. **No se cobra** por Melora ni por el acceso a la instancia, y **no hay publicidad** en ninguna pantalla que muestre datos de Last.fm.
3. **No se sublicencian datos de Last.fm** (4.3.3). En particular, **la API de MeloraServer no reexpone datos crudos de Last.fm** a clientes de terceros como si fuera un servicio de datos. Esto está prohibido **con o sin** monetización.
4. **Prohibido scrapear Last.fm** (2.6): solo se usan métodos documentados de la API. Nada de HTML, nada de endpoints no publicados.
5. **Nunca** se empaqueta una `api_key` o un `shared_secret` compartidos en el binario, el repositorio o la imagen.
6. **Adaptador desconectable**: apagar Last.fm y ejecutar la purga de §10 **no** debe requerir rehacer el motor de recomendaciones ni ninguna otra parte del producto. Un cambio de modelo de negocio se resuelve desactivando el adaptador. Esto ya lo exigía ADR-0002; aquí adquiere además valor legal y de continuidad.

**[NO VERIFICADO]:** el ToS **no define** "non-commercial", ni se pronuncia sobre donaciones, patrocinio o distribución del software sin credenciales. Si aparece monetización, alojamiento comercial o publicidad, **hay que revisar antes** los términos con `partners@last.fm`; sin acuerdo, la licencia decae y se activa 9.3.

### 13. Superficie de contrato y eventos (ADR-0011, ADR-0009)

**Endpoints** (forma, no esquema): `POST /api/v1/me/integrations/lastfm/link` (inicia, devuelve URL de autorización), `POST …/link/complete` (fallback sin callback), `GET /api/v1/me/integrations/lastfm` (estado: `not_linked` | `pending` | `linked` | `auth_error`, con `username`, fecha de última sincronización y el estado de la sincronización de loved —en cola, paginando, resolviendo o inactiva; recuento `pending_resolution` y `resolution_complete` (§5)—, **nunca** la `sk`), `DELETE /api/v1/me/integrations/lastfm` (desvincular, con el recuento de scrobbles pendientes en la previsualización), `POST …/loved/sync` (sincronización bajo demanda, sujeta a cuota), y en administración el estado de credenciales y la purga total. El **callback público** es el único endpoint sin sesión (ADR-0006 §11).

**Errores** mapeados a la taxonomía de ADR-0011 §2: `not_linked`, `rate_limited` (con `Retry-After`), `unavailable`, `transient`, `upstream_changed`. **Nunca** secretos en `detail`, `errors` ni `title`.

**Eventos SSE** ya previstos en ADR-0009 §catálogo: `account.link_changed`, `lastfm.loved_sync.progress`, `lastfm.loved_sync.completed` (con la semántica de pendientes de §5), `personalization.status_changed`, `personalization.invalidated`, `admin.provider_health_changed`. Se respetan sus invariantes: **estado, no deltas**; nada que solo viaje por el canal; **ningún secreto** y **ninguna actividad de otro usuario**.

---

### Reconciliación de desvinculaciones tras restaurar (D-88, D-94)

Una **desvinculación posterior al backup** se reaplica durante la reconciliación: la `session key` restaurada **se elimina de nuevo**, se desactivan el scrobbling y la sincronización de loved tracks, y se aplica la purga de datos que exige el ToS 9.3. La operación es **idempotente y ejecutable sin el worker**, invocada por la API del módulo (ADR-0003, frontera 13).

**Fail safe (D-88):** el usuario **vuelve a enlazar** Last.fm. No se intenta reconstruir ningún secreto que no esté en el backup restaurado, y **el Security Reconciliation Journal nunca contiene session keys** ni ningún otro secreto externo: solo registra que hubo una desvinculación y de qué proveedor.

**Outbox de scrobbles.** El del usuario afectado se purga de forma **determinista y sin envío final**: los scrobbles pendientes de una cuenta cuya vinculación fue revocada **no se envían**. Enviarlos usaría una credencial que el usuario ya había retirado.

**Usuario eliminado después del backup.** Su vinculación, su outbox y sus datos de Last.fm se purgan en la misma fase, coherente con D-24 y con las obligaciones de borrado del ToS 9.3.

## Rationale

- **Generar el token en el servidor y guardar `token → user_id` en nuestra base de datos** resuelve el problema de seguridad del callback **sin depender de comportamiento no verificado**. Es la única opción que satisface §0.1 dado que el protocolo carece de `state`.
- **HTTPS con fallo cerrado** es la única postura compatible con `security.md` cuando el transporte funciona pero no está garantizado: el coste de equivocarse degradando es una fuga de la credencial permanente de un usuario; el coste de fallar cerrado es perder una capacidad opcional.
- **El outbox propio** no es redundancia: es la **única** fuente posible de idempotencia, porque el protocolo no ofrece ninguna. La clave única `(user_id, identidad, timestamp)` convierte un reintento en un no-op y el FIFO por usuario cumple la obligación oficial de orden.
- **La retención propia del outbox** se deduce de esa misma idempotencia: una fila terminal no puede purgarse mientras un reenvío admisible pueda llegar, y por eso la ventana de envío acota a la vez qué se admite y cuánto se conserva. Acoplarla a la atribución de descargas (D-58) mezclaría dos datos con propósitos distintos, y bastaría cambiar uno de los dos parámetros para romper la idempotencia sin que nadie lo notara.
- **Dos ritmos de sincronización de loved** es la consecuencia directa de que los unloves solo se detecten por diferencia de conjuntos. Hacer diaria la pasada completa gastaría el presupuesto de la instancia en detectar un evento raro.
- **Separar paginación y resolución**, con un estado `pending_resolution` propio y el diff calculado sobre la instantánea de Last.fm y no sobre lo resuelto, es lo que permite someter la resolución al tope global de ADR-0014 sin que la lentitud se convierta en pérdida: el único camino a un borrado sigue siendo una paginación completa, y esperar turno no es ausencia.
- **50 MB frente a 100 MB** protege del único límite que sí es numérico y contractual, absorbiendo el error de medida y la posibilidad de que Last.fm revise el cap a la baja.
- **20/80 con equidad** es el reparto que garantiza que "Vincular Last.fm" o "Me gusta" respondan aunque un usuario esté importando 20 000 loved tracks, sin permitir que ese usuario se quede el fondo para siempre.
- **No inventar cifras de req/min** evita el peor fallo posible aquí: escribir en el código una constante que parezca oficial y que nadie vuelva a cuestionar. Un controlador adaptativo dice la verdad sobre lo que sabemos.
- **Atribución provisional** es la opción honesta: cumplir lo que sí es accionable (enlaces y crédito) y registrar como incumplimiento externo lo que no se puede cumplir, en lugar de inventar una frase de marca ajena.
- **Separar "desvincular" de "revocar"** evita que la UI afirme algo falso sobre una cuenta de terceros, que es tanto un problema de confianza como de seguridad.

## Consequences

### Positive
- D-42 queda cerrada con el protocolo real verificado: no se escribe ni una línea de OAuth 2.0, ni maquinaria de refresh que no existe.
- El callback público no puede crear una vinculación arbitraria, ni siquiera con un volcado de la base de datos.
- Los scrobbles sobreviven a reinicios, a caídas de Last.fm y a rate limiting sin duplicarse ni desordenarse.
- Ningún fallo de Last.fm —incluido el más severo, la pérdida de HTTPS— afecta al catálogo, la reproducción, las descargas ni las playlists.
- Los tres límites contractuales (no comercial, cap de datos, atribución) tienen un mecanismo concreto y medible, no una nota al pie.
- La instancia no puede autolesionarse con el rate limit compartido: hay una sola puerta de salida con presupuesto y equidad.
- Desvincular y borrar un usuario dejan el sistema en un estado verificable, con la `sk` realmente destruida.
- Apagar Last.fm por completo es una operación soportada, no una cirugía.
- El outbox tiene un tamaño acotado por construcción y su retención se puede verificar con métricas, sin depender de otra política.
- La sincronización de loved no puede generar una tormenta contra YouTube Music ni borrar likes por falta de presupuesto: comparte el tope global de ADR-0014 y el diff es independiente de la resolución.

### Negative / trade-offs
- **El transporte seguro se apoya en comportamiento observado**, no en un compromiso escrito. Es un riesgo residual real que se monitoriza, no se elimina.
- La detección de unloves es semanal por defecto: un usuario que desama algo en Last.fm puede tardar días en verlo reflejado en Melora.
- La política de timeout prefiere perder un scrobble antes que duplicarlo: en el peor caso, alguna escucha no aparecerá en Last.fm.
- Una indisponibilidad de Last.fm, o una sesión revocada sin revincular, que dure más que la ventana de envío (14 días por defecto) **descarta** los scrobbles de ese periodo. Lo mismo ocurre con las reproducciones que un cliente sin conexión reporte fuera de esa ventana.
- Con el tope global de YouTube Music (ADR-0014 §3.3.1), una importación grande o muchas vinculaciones simultáneas pueden tardar **días** en convertir todos los loved en likes, y el escalonado retrasa el inicio de cada importación. El usuario ve pendientes, no errores.
- El presupuesto de 50 MB **limita la calidad alcanzable de los mixes** en instancias grandes: menos caché de similares implica más llamadas, y el presupuesto de llamadas también es finito. ADR-0014 hereda esa tensión.
- El controlador adaptativo puede ser **más lento de lo necesario** durante sus primeras horas de vida, por diseño.
- La atribución queda provisional e incompleta respecto a la letra del ToS, por causa externa.
- `track.love`/`unlove` por nombre producirá desajustes que ninguna normalización elimina del todo.
- Sin backfill histórico, un usuario con Last.fm recién vinculado no ve sus reproducciones anteriores reflejadas allí.
- Dos clientes HTTP y dos cachés separadas (personal y compartida) son más piezas que un cliente único; la separación es obligatoria por privacidad y por borrado.

## Qué queda abierto

1. **Confirmación escrita de Last.fm sobre HTTPS** (§1.5). Acción del owner; hasta entonces R1 permanece abierto y monitorizado.
2. **Confirmación escrita de Last.fm sobre atribución** (§9). Acción del owner; el crédito actual es provisional por D-65.
3. ~~**Política ante timeout de scrobble** (§4): aquí se decide "no reenviar lo `unconfirmed`" con reintento manual. Requiere confirmación explícita del owner porque implica aceptar una posible pérdida.~~ **Resuelta por D-293.3** (enmienda ADR-0034 / D-293.3, 2026-10-30).
4. **Confirmación del fallback sin callback** (§3): se incluye en v1 por D-48; el owner puede retirarlo si exige callback siempre.
5. **Valores por defecto finales** del presupuesto de llamadas (§7), de las frecuencias de sincronización (§5) y del escalonado de importaciones iniciales (`loved_initial_import_jitter`, `loved_initial_import_concurrency`, §5), a calibrar con uso real. Son configuración, no arquitectura.
6. **ADR-0014 (Recommendation & Mix Generation)**: estrategias, umbrales de cobertura de D-49, coste del matching contra YouTube Music (R5) y consumo de la caché escasa (R11).
7. ~~Registrar D-63 a D-67 en `docs/discovery/open-questions.md` §0.~~ **Hecho el 2026-09-12:** D-63 a D-67 están registradas en §0, que es su fuente canónica.
8. ~~**Valores iniciales de la retención del outbox** (§4): 14 días de ventana de envío, 14 días de retención de lápidas y 10 intentos. La estructura de la política es arquitectura (D-84.6); los valores son configuración propuesta y requieren confirmación del owner, en especial porque fijan cuánto dura una caída antes de que se pierdan scrobbles.~~ **Resuelta por D-293.6** (enmienda ADR-0034 / D-293.6, 2026-10-30).

## Validation / revisit trigger

Se revisa este ADR si ocurre cualquiera de estas cosas:

1. **Last.fm responde por escrito** sobre HTTPS (§1.5): una confirmación cierra R1; una negativa obliga a reevaluar si se envían `sk` en absoluto.
2. **Cambia el comportamiento de HTTPS** de `https://ws.audioscrobbler.com/`: la sonda falla de forma sostenida, deja de responder por TLS, cambia de dominio o de certificado de forma incompatible, o la primera prueba real descubre que los **POST de escritura** se comportan distinto sobre TLS. Con fallo cerrado (D-63) la integración queda no disponible sin afectar al resto de Melora.
3. **Last.fm responde sobre atribución** (§9): publicación de un activo oficial o de normas de marca ⇒ se sustituye el crédito provisional (D-65).
4. **Last.fm actualiza el Reasonable Usage Cap** o aclara si se aplica por instancia o agregado ⇒ se adapta el presupuesto de §8 **sin cambiar el dominio** (D-64).
5. **Last.fm publica límites numéricos**, cabeceras de cuota o `Retry-After`, o cambia el alcance por IP del error 29 ⇒ el controlador adaptativo pasa a respetar la cifra oficial (D-67).
6. Se observan **errores 29 recurrentes** en instancias normales, o un **26** en cualquier instancia: el presupuesto por defecto es demasiado alto.
7. **Cambian los términos de servicio o la API**: uso no comercial (D-51), obligaciones de borrado (ToS 9.3) o la definición contractual de "Last.fm Data".
8. **Aparece o desaparece un endpoint utilizado** por este ADR (autenticación, scrobbling, now playing, love y unlove, loved tracks, top artists, artistas similares o tags), o **aparece un método de recomendaciones o de deltas/webhooks**, que simplificaría §5 y cambiaría el papel de Last.fm en ADR-0014.
9. **Cambia el mecanismo de autenticación**: Last.fm abandona el esquema de token, `sk` sin caducidad y firma `api_sig`, introduce OAuth 2.0 o caducidad de sesión, o cambia cómo valida el callback.
10. **Last.fm empieza a ofrecer idempotencia o identificadores de scrobble**, lo que permitiría simplificar el outbox propio de D-43.
11. Se miden **duplicados o pérdidas de scrobbles** en uso real, o se descubre por observación el valor del límite diario o de las ventanas de timestamp. Si el umbral observado del código 3 es menor que `scrobble_enqueue_window_days`, se reduce la ventana de §4.
12. **La medida de bytes de categoría A** demuestra que 50 MB es inalcanzable con una calidad de mix aceptable, o que sobra con mucho.
13. **Cambia el modelo de negocio** (monetización, alojamiento comercial, publicidad, API pública): se activa §12 y, sin acuerdo previo, la purga de §10.

## Enmienda 2026-12-12 (D-462/D-463/D-464)

Contexto y decisiones en ADR-0002 E.11-E.12; diseño en `docs/plans/listenbrainz-graph-provider.md` §1.9.

- **§10, paso 6 (desvincular):** ya no invalida ni borra los mixes: mixes, radio y recomendaciones existen sin Last.fm
  vinculado y se regeneran con lo que funcione. Siguen el refresco reactivo por `account.link_changed { state: unlinked }`
  y los pasos 1-5 (la `sk` y los datos de Last.fm del usuario). `reason_code` se deriva al servir, sin migrar el CHECK.
- **§10, fin de la integración de la instancia:** la purga borra del grafo compartido sólo `provider = 'lastfm'`; lo de
  ListenBrainz no se toca. Los mixes y `mix_candidate_resolution` se siguen borrando y se regeneran con lo que funcione.
