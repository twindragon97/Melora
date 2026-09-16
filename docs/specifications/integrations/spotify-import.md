# Importación de playlists de Spotify — especificación de integración

> **Fecha de verificación: 2026-09-12.**
> Decisión vinculante principal: **D-40** (`SpotifyScraperImportProvider` sin credenciales). También D-01 (no copiar código GPL), D-30, D-31, D-32.
> **Base de partida:** `docs/discovery/downtify-map.md` §5 y `docs/discovery/downtify-reuse-matrix.md`. Aquí **no se repite** ese trabajo; solo se baja al código donde el mapa no tenía el detalle necesario para escribir un contrato.
> `downtify/` es **read-only** y no se ejecutó. Toda evidencia es lectura estática, en formato `ruta:línea`.

## 0. Clasificación de la evidencia

| Marca | Significado |
|---|---|
| **[DOWNTIFY]** | Comportamiento leído en el código de `downtify/`. Es **comportamiento observado de una implementación de referencia**, no documentación de Spotify. |
| **[SPOTIFY-OFICIAL]** | Documentación oficial de Spotify for Developers, consultada el 2026-09-12 (solo aplica a §8, la alternativa futura). |
| **[NO VERIFICADO]** | No confirmado. |

**Aviso de fondo:** Spotify **no documenta** ninguna de las superficies que usa este mecanismo. No existe especificación oficial del embed ni de `api-partner.spotify.com`. D-40 ya asume explícitamente ese riesgo.

**Aviso de licencia (D-01):** lo que sigue describe **hechos** (URLs, nombres de parámetros, forma de los datos) y **comportamiento**, que no son objeto de copyright. No se transcribe la expresión del código de Downtify. La implementación de Melora debe escribirse desde esta especificación, sin copiar ni traducir línea a línea.

---

## 1. Mecanismo verificado, paso a paso

### 1.1 Parseo de la URL

- Se aceptan tanto URIs `spotify:<tipo>:<id>` como URLs `open.spotify.com/[intl-xx/]<tipo>/<id>`, con los tipos `track`, `album`, `playlist`, `artist`, `episode`, `show` (`downtify/downtify/spotify.py:19-24`, `47-61`) **[DOWNTIFY]**.
- El segmento de idioma `intl-xx` es opcional y debe ignorarse.
- Aunque el regex reconoce seis tipos, la resolución solo implementa `track`, `album` y `playlist`; el resto se rechaza (`spotify.py:731-744`, que lanza `Unsupported Spotify entity type`) **[DOWNTIFY]**.

### 1.2 Metadata sin credenciales: la página de embed

- Petición `GET https://open.spotify.com/embed/<tipo>/<id>` (`spotify.py:65`) **[DOWNTIFY]**.
- Cabeceras usadas: un **User-Agent de Chrome de escritorio** y `Accept-Language: en-US,en;q=0.9` (`spotify.py:26-29`, `68-71`).
- Del HTML se extrae el JSON del script `id="__NEXT_DATA__"` (`spotify.py:75-79`) y se localiza la entidad probando varias rutas del payload, porque la forma no es estable: `props.pageProps.state.data.entity`, `props.pageProps.entity`, `props.pageProps.data.entity` (`spotify.py:141-155`) **[DOWNTIFY]**.

> El fallback múltiple del paso anterior es, por sí mismo, evidencia de que **el esquema del embed cambia**. Melora debe tratar la forma del payload como inestable por diseño.

### 1.3 El token anónimo

- El propio payload del embed incluye un **access token de sesión web anónima**, en la ruta `props.pageProps.state.settings.session.accessToken` (`spotify.py:527-534`) **[DOWNTIFY]**.
- No hay login, ni registro de aplicación, ni client credentials. Ese es exactamente el punto de D-40.
- **La caducidad de ese token es [NO VERIFICADO].** Downtify lo obtiene y lo usa inmediatamente en la misma operación, sin cachearlo. **Melora debe hacer lo mismo: usarlo dentro de la misma importación y no persistirlo nunca.**

### 1.4 Paginación completa: GraphQL privado

- Endpoint: `GET https://api-partner.spotify.com/pathfinder/v1/query` (`spotify.py:537`) **[DOWNTIFY]**.
- Parámetros de consulta:
  - `operationName=fetchPlaylist`
  - `variables` (JSON): `uri = spotify:playlist:<id>`, `offset`, `limit`, más dos flags booleanos del cliente web (`enableWatchFeedEntrypoint`, `includeEpisodeContentRatingsV2`) (`spotify.py:610-618`).
  - `extensions` (JSON): `persistedQuery` con `version: 1` y un **`sha256Hash` fijo hardcodeado** (`spotify.py:541-543`, `619-624`).
- Cabeceras: `Authorization: Bearer <token anónimo>`, el User-Agent de Chrome y `app-platform: WebPlayer` (`spotify.py:626-630`).
- **Paginación:** bloques de `limit = 100`; se avanza `offset += len(items)` y se para cuando no vienen ítems o `offset >= content.totalCount` (`spotify.py:646-668`) **[DOWNTIFY]**.
- La respuesta se lee en `data.playlistV2`, con `name` y `content.items[]` (`spotify.py:643`, `656-664`).
- **Fallback:** si no hay token o la paginación GraphQL falla, se vuelve a los datos del embed, que están **limitados a unos 50-100 temas** (`spotify.py:671-684`; límite documentado en `downtify-map.md:87`) **[DOWNTIFY]**.

El comentario del propio código indica dónde vive el hash en el bundle del reproductor web y advierte de que hay que actualizarlo cuando la API devuelva `PersistedQueryNotFound` (`spotify.py:538-540`) **[DOWNTIFY]**. Es decir: **el hash es un valor que caduca con cada despliegue del web player de Spotify.**

### 1.5 Fecha de lanzamiento de álbum: un segundo scraping

Los payloads de embed de álbum a menudo traen `releaseDate` a `null`. Downtify recurre entonces a la página canónica `open.spotify.com/album/{id}` y extrae la meta `music:release_date` o el campo `datePublished` (`spotify.py:31-44`) **[DOWNTIFY]**.

Detalle llamativo y frágil: para esa petición usa deliberadamente un **User-Agent mínimo** (`'Mozilla/5.0'`, `spotify.py:34`), porque Spotify sirve un HTML distinto —más rico en Open Graph— a agentes no-Chrome. Melora puede necesitar el mismo truco, pero debe documentarlo como lo que es: **una dependencia de un comportamiento de negociación de contenido no documentado y especialmente volátil.**

---

## 2. Metadata que se obtiene realmente

Campos normalizados por Downtify (`spotify.py:425-440` para el embed; `spotify.py:589-602` para GraphQL) **[DOWNTIFY]**:

`song_id` (id de Spotify), `name`, `artists[]`, `artist` (cadena unida), `album_name`, `cover_url`, `duration` (segundos; en GraphQL viene de `trackDuration.totalMilliseconds`), `url`, `explicit` (en GraphQL, de `contentRating.label == "EXPLICIT"`), `release_date`, `year`, `source`.

Para álbumes se añaden `track_number` y `album_track_total` (`spotify.py:449-490`).

Artwork: se elige la fuente de mayor `width` de la lista de `coverArt.sources` (`spotify.py:175-182`) **[DOWNTIFY]**.

### 2.1 Huecos frente a lo que exige D-40 — atención

D-40 fija el modelo normalizado: `playlist_id`, **título, descripción, propietario, artwork** y `tracks[]`. Verificación:

| Campo exigido por D-40 | ¿Lo obtiene el mecanismo de referencia? |
|---|---|
| `playlist_id` | Sí |
| Título | Sí (`playlistV2.name`, o el `name`/`title` del embed) |
| Artwork de playlist | Sí (cover de la entidad del embed) |
| **Descripción** | **No.** Downtify no extrae ninguna descripción de playlist (grep `description` en `spotify.py`: sin coincidencias de extracción) |
| **Propietario** | **No.** Downtify no extrae `owner`/`ownerV2` en ningún punto |
| Tracks con título, artistas, álbum, duración, artwork, IDs y posición | Sí, salvo los matices de §2.2 |

**Que `playlistV2` exponga `description` y `ownerV2`, y con qué nombre exacto, es [NO VERIFICADO]:** el mecanismo de referencia nunca los pidió, así que no hay evidencia. **Acción obligatoria antes de implementar:** confirmar empíricamente si esos campos existen en la respuesta. Si no existieran, D-40 tendría que relajar "propietario" y "descripción" a campos opcionales — y conviene saberlo **antes**, porque D-30 los quiere en la **vista previa** de la importación ("portada, nombre, autor o propietario cuando esté disponible, número de canciones"). La redacción de D-30 ("cuando esté disponible") ya deja margen; la de D-40 es más tajante.

### 2.2 Otros límites conocidos

- **No se obtiene ISRC** (`downtify-map.md:88`) **[DOWNTIFY]**. Combinado con que YouTube Music tampoco lo da (ver `youtube-music.md` §1.5), **ninguna de las dos fuentes de v1 aporta ISRC**: la identidad canónica (DT-Q7) no puede apoyarse en él.
- En las filas de playlist del embed **no hay artista estructurado ni portada por pista**: los artistas se derivan partiendo el texto `subtitle` por comas (`spotify.py:516-524`) y la portada cae a la de la playlist (`spotify.py:506-512`) **[DOWNTIFY]**. La vía GraphQL sí da artistas estructurados y portada de álbum, y por eso debe ser el camino principal.
- `duration` se normaliza a **segundos enteros**, perdiendo precisión de milisegundos. Para el matching por duración de D-33 conviene **conservar los milisegundos originales** en vez de truncar como hace la referencia.

---

## 3. Errores observados y señales que debe emitir el proveedor

Condiciones de error presentes en la implementación de referencia (`spotify.py:81, 155, 642, 727, 736, 744`) **[DOWNTIFY]**: payload de embed no encontrado, entidad no encontrada en el payload, errores GraphQL, nombre de artista ilegible, URL no reconocida y tipo de entidad no soportado. Además, las peticiones HTTP usan `raise_for_status()`, de modo que cualquier 4xx/5xx aborta.

D-40 exige que el fallo sea **claro, observable y nunca silencioso**. Taxonomía propuesta para `SpotifyScraperImportProvider`:

| Señal | Cuándo | Acción en MeloraClient |
|---|---|---|
| `URL_UNSUPPORTED` | La URL no es de Spotify o es de un tipo no soportado (`artist`, `show`, `episode`) | Mensaje concreto al usuario |
| `NOT_FOUND` | 404 del embed: playlist inexistente, privada o retirada | "No se ha encontrado la playlist o no es pública" |
| `EMBED_SHAPE_CHANGED` | Falta el script `__NEXT_DATA__` o ninguna de las rutas de entidad conocidas resuelve | **Importación no disponible** + alerta operativa |
| `TOKEN_NOT_FOUND` | El payload ya no contiene el access token anónimo | Ídem |
| `TOKEN_REJECTED` | 401/403 en `api-partner` | Ídem, con reintento acotado |
| `PERSISTED_QUERY_NOT_FOUND` | La API responde que el `sha256Hash` ya no existe | **Señal de rotura por despliegue de Spotify.** Alerta de máxima prioridad |
| `RATE_LIMITED` | 429 | Backoff; informar de reintento |
| `UPSTREAM_UNAVAILABLE` | 5xx o timeouts | Reintento con backoff |
| **`INCOMPLETE_RESULT`** | **`len(tracks) < content.totalCount` al terminar la paginación** | **Fallo explícito de la importación** |

`INCOMPLETE_RESULT` es la señal más importante y no existe en la referencia: Downtify, si la paginación GraphQL falla, **degrada en silencio** al embed y devuelve una playlist recortada a ~50-100 pistas (`spotify.py:671-684`) **[DOWNTIFY]**. Eso es exactamente el modo de fallo que D-40 prohíbe ("nunca debe fallar en silencio ni crear playlists incompletas como si la importación hubiera ido bien").

**Regla para Melora:** el proveedor **debe** devolver siempre el `total` declarado por el origen junto a las pistas obtenidas, y la capa de importación **debe** comparar ambos antes de crear nada. La degradación al embed solo es aceptable si se marca el resultado como parcial y el usuario lo confirma explícitamente; nunca de forma transparente.

---

## 4. Modelo normalizado que devuelve el proveedor

Según D-40, más los campos de trazabilidad que exigen §3 y D-31:

```
PlaylistImportResult
  source                "spotify"
  playlist_id           id de Spotify
  title
  description           opcional  (ver §2.1)
  owner                 opcional  (ver §2.1)
  artwork               url de origen (Melora la cachea y la sirve, D-41)
  declared_total        totalCount del origen
  tracks[]              ImportedTrack
  completeness          complete | partial
  retrieval_path        graphql | embed_fallback
  fetched_at

ImportedTrack
  position              posición en la playlist (0..n-1)
  title
  artists[]             estructurado
  album
  duration_ms           milisegundos, sin truncar
  artwork               url de origen
  external_ids          { spotify_track_id, spotify_uri }
  explicit
  release_date / year   cuando exista
```

Notas de contrato:

- **`completeness` y `retrieval_path` no son opcionales.** Son lo que permite cumplir la prohibición de fallo silencioso y lo que hace diagnosticable una rotura.
- **Ni un solo campo específico de Spotify puede filtrarse fuera del proveedor** (D-40). El resto de MeloraServer consume `PlaylistImportResult`, nunca `song_id` ni estructuras del embed.
- `external_ids` se conserva porque D-31 exige recordar el origen para el "Volver a sincronizar" manual.
- La resolución contra YouTube Music y el matching (D-33) ocurren **después** y **fuera** de este proveedor.

---

## 5. Puntos que se romperán cuando Spotify cambie

Ordenados por probabilidad estimada:

| # | Punto de rotura | Disparador | Síntoma |
|---|---|---|---|
| 1 | **`sha256Hash` de la persisted query** | Cualquier despliegue del web player | `PERSISTED_QUERY_NOT_FOUND` |
| 2 | **Ruta del access token en el payload** | Refactor del estado del embed | `TOKEN_NOT_FOUND` |
| 3 | **Forma de `__NEXT_DATA__` / ruta de la entidad** | Cambio de framework o de SSR | `EMBED_SHAPE_CHANGED` |
| 4 | **Esquema de `playlistV2` / `TrackResponseWrapper`** | Evolución del esquema GraphQL | Pistas vacías o `INCOMPLETE_RESULT` |
| 5 | **Negociación de contenido por User-Agent** (§1.5) | Endurecimiento anti-bot | Se pierde la fecha de lanzamiento |
| 6 | **Bloqueo por UA/IP o exigencia de cookies** | Antibot | 403/429 sistemáticos |
| 7 | Retirada o autenticación del endpoint `api-partner` | Decisión de producto de Spotify | Rotura total; solo queda el fallback recortado |

**Requisito de aislamiento (D-40):** todos estos puntos viven en **un único módulo**. Una rotura aquí no puede afectar al catálogo, la reproducción, Last.fm ni las descargas de YouTube Music. Recomendación adicional: un **check de salud** del proveedor que permita a MeloraClient mostrar "La importación desde Spotify está temporalmente no disponible" **antes** de que el usuario pegue una URL, en vez de después.

---

## 6. Riesgo de términos de servicio

El mecanismo usa superficies no documentadas y **reutiliza un token de sesión del reproductor web de Spotify** emitido para otro propósito. El riesgo respecto a los ToS de Spotify es real y **ya fue aceptado explícitamente por el owner en D-40** ("Riesgo aceptado"). Se deja constancia aquí sin reabrir la decisión.

---

## 7. Diferencias deliberadas frente al mecanismo de referencia

Puntos donde Melora **no** debe imitar a Downtify:

1. **Sin degradación silenciosa** al fallback del embed (§3).
2. **Conservar milisegundos** de duración (§2.2).
3. **Obtener propietario y descripción**, o declararlos ausentes de forma explícita (§2.1).
4. **No persistir jamás el token anónimo** (§1.3).
5. **No aceptar datos de pista enviados por el cliente.** `POST /api/download/batch` de Downtify acepta song dicts arbitrarios del cliente, incluido `cover_url`, que el servidor luego descarga — un vector de SSRF (`downtify-map.md:156`, `downtify-reuse-matrix.md` punto 10). En Melora, el servidor es la única fuente de verdad de la metadata importada.
6. **Timeouts, reintentos y backoff explícitos** por petición, no `raise_for_status()` a secas.
7. Nada de `nocheckcertificate` ni equivalentes (D-48).

---

## 8. Alternativa futura: la Web API oficial de Spotify

Sección breve, como pide el encargo. **No es un requisito de v1** (D-40).

**Verificado el 2026-09-12 [SPOTIFY-OFICIAL]:**

- Rate limits: se calculan sobre una **ventana móvil de 30 segundos**; al excederlos se recibe **429**, normalmente con cabecera **`Retry-After`** en segundos. Hay dos modos de cuota: **development mode** (por defecto, límite bajo) y **extended quota mode** (previa solicitud). Fuente: `https://developer.spotify.com/documentation/web-api/concepts/rate-limits`.
- Obtener las pistas de una playlist: `GET /playlists/{playlist_id}/tracks`, con **OAuth 2.0** y, para playlists privadas, el scope `playlist-read-private`. **Paginación por `limit`/`offset` con máximo 50 por petición.** Cada ítem incluye `added_at`, `added_by`, `is_local` y el objeto de pista. Fuente: `https://developer.spotify.com/documentation/web-api/reference/get-playlists-tracks`. *(La página consultada marca además una deprecación relativa al campo `track` frente a `item`; el alcance exacto de esa nota es ambiguo en el extracto y debe reverificarse antes de adoptar esta vía.)*
- **Restricciones de noviembre de 2024:** desde el 27-11-2024, las **nuevas** aplicaciones no pueden usar *Related Artists*, *Recommendations*, *Audio Features*, *Audio Analysis*, *Get Featured Playlists* ni *Get Category's Playlists*, y se retiraron las URLs de preview de 30 segundos. Las apps con acceso extendido previo no se vieron afectadas. Fuente: `https://developer.spotify.com/blog/2024-11-27-changes-to-the-web-api`. *(Confirmado por búsqueda en dominios oficiales el 2026-09-12; la URL directa del blog devolvió 404 a la herramienta de fetch, por lo que el detalle literal queda como [NO VERIFICADO] y debe reconfirmarse antes de basar ninguna decisión en él.)*

**Lectura para Melora:** la vía oficial exige registrar una aplicación y OAuth 2.0 — justo lo que D-40 quiere evitar —, pagina de 50 en 50 en lugar de 100, y ha demostrado ser **también** inestable en cuanto a disponibilidad de endpoints. A cambio, es estable en formato y legítima respecto a los ToS. Encaja bien como **segundo `PlaylistImportProvider` opcional**, que un admin podría configurar, nunca como requisito. La arquitectura de D-40 (interfaz `PlaylistImportProvider`) ya lo permite sin cambios.

---

## 9. Riesgos y preguntas

| # | Riesgo | Severidad |
|---|---|---|
| R1 | El `sha256Hash` caduca con cada despliegue del web player: rotura recurrente y previsible | Alta |
| R2 | Degradación silenciosa a playlists incompletas si se copia el comportamiento de referencia | Alta (mitigada por `INCOMPLETE_RESULT`) |
| R3 | Propietario y descripción exigidos por D-40 **no están evidenciados** como obtenibles | Media |
| R4 | Sin ISRC en ninguna de las dos fuentes de v1: impacta en DT-Q7 | Alta |
| R5 | Riesgo de ToS por usar superficies no documentadas y un token ajeno | Aceptado (D-40) |
| R6 | Endurecimiento antibot (UA, cookies, IP) que rompa incluso el embed | Media |

### Preguntas para el owner

1. **§2.1:** si `owner` y `description` no resultan obtenibles, ¿se aceptan como campos opcionales en D-40, alineándolos con el "cuando esté disponible" de D-30?
2. **§3:** ante una paginación incompleta, ¿se prefiere fallar la importación entera (recomendado) o ofrecer al usuario importar explícitamente una playlist parcial marcada como tal?
3. **§8:** ¿se quiere dejar planificado un `SpotifyOfficialImportProvider` opcional, o se descarta mientras el scraper funcione?
