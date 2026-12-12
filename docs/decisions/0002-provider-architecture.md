# ADR-0002: Arquitectura de proveedores externos

- Status: Accepted
- Date: 2026-09-12
- Decisiones vinculantes que lo condicionan: **D-02** (contrato `DownloadProvider`, única fuente YouTube Music en v1), **D-13** (`RecommendationProvider`, el motor no se acopla a Last.fm), **D-14** (sin proveedor vinculado no hay recomendaciones), **D-15** (patrón reutilizable de estado de cuenta vinculada), **D-16** (`AudioSource`, `LocalLibrarySource` futuro), **D-29** (credenciales de YouTube a nivel de instancia, cifradas), **D-32** (`MetadataProvider`; Spotify solo para importar), **D-37** (no prometer calidades irreales), **D-40** (Spotify aislado en un módulo, fallo visible y contenido), **D-42/D-43/D-44** (Last.fm: vinculación, scrobbling y loved tracks desde el servidor).
- Resuelve el residuo de §0.1: "cómo se llaman y cómo se relacionan `AudioSource`, `DownloadProvider`, `MetadataProvider` y `PlaylistImportProvider`".
- Depende de: ADR-0001 (identidad canónica).

## Context

Discovery dejó cinco nombres de abstracción repartidos por distintas decisiones: `MetadataProvider` (D-32), `DownloadProvider` (D-02), `AudioSource` (D-16), `PlaylistImportProvider` (D-40) y `RecommendationProvider` (D-13). No fueron diseñados juntos, así que se solapan: `AudioSource` y `DownloadProvider` describen casi el mismo seam, y "Last.fm" aparece a la vez como recomendador, como destino de scrobbles, como origen de loved tracks y como cuenta vinculada.

A la vez, `.claude/rules/architecture.md` exige preferir la arquitectura más simple y evitar abstracciones especulativas. En v1 **todas** las implementaciones previstas son una por contrato. Hay que justificar cada puerto que sobreviva, o eliminarlo.

Las tres superficies externas tienen naturalezas muy distintas:

| Superficie | Estabilidad | Credenciales | Consecuencia de su caída |
|---|---|---|---|
| YouTube Music (ytmusicapi, yt-dlp) | API interna no oficial, se rompe con frecuencia | Instancia, opcionales (D-29) | No hay búsqueda ni descargas: Melora casi no funciona |
| Spotify (embed + GraphQL privado) | Muy frágil, hash persistido, riesgo de ToS | Ninguna (D-40) | Solo cae la importación de playlists |
| Last.fm | API oficial y estable | Por usuario, cifradas (D-42) | Caen recomendaciones, mixes y scrobbling de ese usuario |

## Options considered

1. **Cero abstracciones: llamar a los SDKs desde los casos de uso.** Rechazada: contradice D-02, D-13, D-16, D-32 y D-40, y haría imposible contener el fallo de Spotify.
2. **Los cinco puertos de Discovery, tal cual.** Rechazada: `AudioSource`/`DownloadProvider` duplicados, y Last.fm quedaría partido o, peor, acoplado al dominio para scrobbling y loved tracks.
3. **Un puerto genérico `MusicProvider` con capacidades.** Rechazada: mezcla en un contrato fuentes con ciclos de vida, credenciales y fragilidad opuestos; una rotura de Spotify tocaría el mismo objeto que sirve la búsqueda (viola D-40).
4. **Elegida: cuatro puertos de dominio alineados con las cuatro *capacidades* del producto, más dos puertos transversales pequeños**, y eliminación explícita de las abstracciones que no aportan.

## Decision

### 1. Criterio para conservar una abstracción

Un puerto con una sola implementación prevista se conserva **solo** si cumple al menos uno de estos tres criterios, y se documenta cuál:

- **(a) Decisión vinculante del owner** lo exige (D-02, D-13, D-16, D-32, D-40).
- **(b) Aísla una superficie de fallo, de ToS o de licencia** que se espera que se rompa o que deba poder desconectarse sin afectar al resto.
- **(c) Cruza una frontera de proceso o de runtime** (los workers Python de ADR-0003) y por tanto necesita un contrato serializable de todas formas.

### 2. Puertos que existen (cuatro de dominio)

| Puerto | Implementación v1 | Consumidores | Justificación |
|---|---|---|---|
| `MusicCatalogProvider` | `YouTubeMusicCatalogProvider` | Search, páginas de artista/álbum, Resolución/Matching, Artwork | (a) D-32 · (b) API interna frágil · (c) ejecuta en el runtime Python |
| `AudioSource` (rol v1: `DownloadProvider`) | `YouTubeMusicAudioSource` | Acquisition/workers | (a) D-02 y D-16 · (b) yt-dlp y anti-bot se rompen a menudo · (c) proceso worker |
| `PlaylistImportProvider` | `SpotifyScraperImportProvider` | Caso de uso "importar playlist" | (a) D-40 · (b) la más frágil y con riesgo de ToS; su fallo debe quedar contenido |
| `RecommendationProvider` | `LastFmRecommendationProvider` | Recommendation Engine / Mix Generator | (a) D-13 y D-14 · (b) depende de una cuenta por usuario que puede no existir |

#### 2.1 `MusicCatalogProvider`: fusión de búsqueda, metadatos y referencias de artwork

D-32 pide `MetadataProvider` para Search, Artist y Album. **No se separan** búsqueda, metadatos y artwork en tres puertos: proceden del mismo upstream, con la misma sesión, el mismo rate limiting y el mismo modo de fallo; separarlos multiplicaría adaptadores sin aportar ninguna sustitución independiente. `MetadataProvider` de D-32 **es** este puerto; el nombre cambia para reflejar que también cubre búsqueda y navegación, sin alterar la decisión.

Capacidades: `searchTracks/Albums/Artists`, `getAlbum`, `getArtist` (discografía completa, D-08), `getTrackCandidates(descriptor)` para el matching de ADR-0001, y **referencias** de artwork (URL de origen + dimensiones), nunca bytes.

Regla de artwork: el fetch de la imagen lo hace **siempre el servidor** desde una URL devuelta por el proveedor (D-41), jamás desde una URL enviada por el cliente. Downtify tiene ahí un riesgo de SSRF documentado (`downtify-reuse-matrix.md`, ítem 10 de las piezas no reutilizables); Melora no lo reproduce.

#### 2.2 `AudioSource`: un único seam, dos nombres de Discovery

**Decisión de nomenclatura** (residuo explícito de §0.1): `AudioSource` (D-16) y `DownloadProvider` (D-02) designan **el mismo puerto**. Se conserva `AudioSource` como nombre del contrato porque es el más general —una fuente local no "descarga"— y `DownloadProvider` como **nombre del rol** que cumple una `AudioSource` remota en v1, para no perder la trazabilidad con D-02.

```
AudioSource
  capabilities: { remote_acquisition: bool, local_scan: bool, provides_technical_metadata: bool }
  probe(trackIdentity, variantKey)  -> disponibilidad + formatos ofrecidos
  acquire(job)                      -> stream + metadatos técnicos reales + eventos de progreso
```

- v1: `YouTubeMusicAudioSource` (`remote_acquisition = true`) — cumple el rol `DownloadProvider` de D-02.
- Futuro: `LocalLibrarySource` (`local_scan = true`, `remote_acquisition = false`) — D-16, fuera de v1.
- El puerto devuelve **datos técnicos reales medidos** (codec, bitrate, sample rate, canales), que son los que la UI puede mostrar (D-37). Nadie afirma calidades que la fuente no entrega.
- **Selección de calidad de origen** (resolución de la tensión §0.1-1 entre D-36 y D-39): el ajuste de servidor "formato y calidad" se traduce en **qué stream se pide a la fuente** en `acquire`, no en una transcodificación posterior al guardado. El asset se almacena tal cual llega (D-39).

#### 2.3 `PlaylistImportProvider`: la frontera más dura del sistema

Contrato: `parseUrl(url) -> ImportRef | NotSupported` y `fetchPlaylist(ImportRef) -> NormalizedImportPlaylist`.

`NormalizedImportPlaylist` es el modelo interno que fija D-40: `playlist_id`, título, descripción, propietario, artwork y `tracks[]` con título, artistas, álbum, duración, artwork, identificadores de origen y posición. **Ningún tipo, campo crudo, cabecera, token ni excepción de Spotify cruza esta frontera.**

Reglas de contención (D-40 y §0.1):
- Todo el scraping, el token anónimo, el hash GraphQL y los User-Agent viven **solo** en ese módulo.
- Errores tipados y observables: `UpstreamChanged`, `RateLimited`, `NotFound`, `Private`, `Unavailable`. **Prohibido el fallo silencioso y prohibido crear una playlist incompleta como si hubiera ido bien.**
- Su indisponibilidad no puede propagarse: la importación no comparte transacción con el catálogo, no comparte pool de conexiones con el streaming y su caída se refleja como estado degradado de una sola capacidad ("La importación desde Spotify está temporalmente no disponible").
- Circuit breaker + estado de salud visible en Administración.
- El resto del flujo (resolver cada pista, comprobar la pool, encolar descargas) **no es de Spotify**: es el pipeline de ADR-0001 y del módulo de adquisición.

#### 2.4 `RecommendationProvider`: señales, no decisiones

Contrato orientado a **señales**, no a "dame un mix": `getTopArtists`, `getLovedTracks`, `getSimilarArtists`, `getSimilarTracks`, `getTags`, `getRecentScrobbles` (enmienda ADR-0035, 2026-10-31: sin `getSimilarTracks` ni etiquetas por usuario). El Recommendation Engine (ADR-0003) combina esas señales con las locales (likes, historial, follows) y aplica la estrategia de mix. Así el motor es de Melora y Last.fm es sustituible (D-13).

Si el usuario no tiene proveedor vinculado, el puerto devuelve `NotLinked` y la capacidad se declara **no disponible** para ese usuario (D-14). No hay fallback a "recomendaciones solo locales". (derogado por la enmienda 2026-12-12)

### 3. Puertos transversales pequeños (dos)

| Puerto | Por qué existe | Implementación v1 |
|---|---|---|
| `ExternalAccountProvider` | **D-15 exige explícitamente** que el patrón de vinculación/desvinculación y de invalidación reactiva sea reutilizable por *cualquier* integración futura. Contrato mínimo: `describeLink()`, `startLink(user)`, `completeLink(callbackPayload)`, `unlink(user)`, `status(user)` | `LastFmAccountProvider` |
| `ScrobbleSink` | Desacopla Playback/History de Last.fm: reproducir no puede depender de una red externa (D-43 exige cola de reintentos con backoff e idempotencia) | `LastFmScrobbleSink` |

`ExternalAccountProvider` no impone protocolo: **no se asume OAuth 2.0** (D-42); el flujo real de Last.fm lo verifica `integration-researcher` antes de implementar, y el puerto solo modela el ciclo de vida del enlace y el estado.

### 4. Abstracciones que se rechazan explícitamente

| Abstracción descartada | Motivo |
|---|---|
| `MetadataProvider` separado de `SearchProvider` | Mismo upstream, misma sesión, mismo fallo. Fusionados en `MusicCatalogProvider`. |
| `ArtworkProvider` | El artwork llega como referencia dentro de los metadatos; el almacenamiento y el mosaico (D-41) son un **servicio del core**, no un proveedor externo. |
| `DownloadProvider` como puerto distinto de `AudioSource` | Es el mismo seam (§2.2). Dos nombres para lo mismo generan adaptadores dobles. |
| `LovedTracksSyncProvider` | La sincronización bidireccional (D-44) es un **flujo de trabajo** que usa `RecommendationProvider` (lectura), el matching de ADR-0001 y servicios de Library. Un puerto propio no tendría segundo consumidor ni segunda implementación. |
| `TranscodingProvider` | ffmpeg es una herramienta, no un proveedor externo intercambiable. Se usa tras un servicio interno `Transcoder` en el módulo Media. |
| Cadena multi-fuente con prioridad, "secondary provider", "archive mirror" | D-02 fija **una** fuente en v1. Un motor de fallback entre fuentes sin segunda fuente real es complejidad especulativa; la UI se ajusta (UI-Q42). (derogado por la enmienda 2026-12-12 sólo para el grafo de recomendación; sigue vigente para el audio) |
| `SpotifySearchProvider` | D-32 prohíbe usar Spotify como motor de búsqueda. |

### 5. Reglas comunes a todos los proveedores

1. **El dominio no conoce ningún proveedor.** Los puertos se declaran en el dominio; los adaptadores viven en `integrations/<proveedor>/`; el cableado ocurre en el composition root. Ninguna entidad de dominio contiene tipos de proveedor: la única unión es `ExternalIdentity` (ADR-0001).
2. **DTOs normalizados en la frontera.** Cada adaptador traduce a modelos de Melora. Se permite guardar un `payload_snapshot` para auditoría, nunca para que el dominio lo interprete.
3. **Taxonomía de errores común:** `Unavailable`, `RateLimited`, `UpstreamChanged`, `NotFound`, `Forbidden`, `NotLinked`, `Transient`. `UpstreamChanged` es de severidad alta y siempre observable (D-40).
4. **Nunca fallo silencioso**: un proveedor no puede devolver lista vacía cuando ha fallado.
5. **Credenciales:** las de instancia (D-29, YouTube: cookies/PO tokens) se leen de un `ProviderCredentialStore` cifrado; las personales (Last.fm, D-42) se cifran por usuario y **no salen del servidor**. Ningún secreto se registra en logs ni se devuelve completo al cliente; la API expone solo estados (`configured`, `not_configured`, `needs_update`, `auth_error`).
6. **Salud y degradación por capacidad:** cada proveedor publica estado; el servidor expone "esta capacidad está degradada" en lugar de errores genéricos. Una capacidad caída nunca degrada otra.
7. **Rate limiting y backoff** por proveedor, en el servidor, compartidos entre usuarios cuando la credencial es de instancia.
8. **Sin llamadas a proveedores en la ruta de streaming**: reproducir un asset ya disponible no puede depender de ninguna red externa.
9. **Ningún proveedor provoca descargas por sí mismo.** Solo el módulo de adquisición crea jobs, y solo por petición explícita del usuario o por la casilla de importación (D-09, D-13, D-31).

### 6. Mapa de capacidades del producto sobre los puertos

| Capacidad (UI) | Puerto | Nota |
|---|---|---|
| Buscar, página de artista, página de álbum | `MusicCatalogProvider` | D-08, D-32 |
| Artwork de todo (con y sin audio) | `MusicCatalogProvider` + servicio Artwork del core | D-41 |
| Descargar audio | `AudioSource` | D-02, D-39 |
| Importar playlist de Spotify por URL | `PlaylistImportProvider` + pipeline propio | D-30, D-31, D-40 |
| Mixes y recomendaciones | `RecommendationProvider` + motor propio | D-13, D-14 |
| Vincular/desvincular Last.fm | `ExternalAccountProvider` | D-15, D-42 |
| Scrobbling y "now playing" | `ScrobbleSink` (outbox) | D-43 |
| Loved tracks bidireccionales | Flujo de Library + `RecommendationProvider` + matching | D-44 |

## Rationale

Cuatro puertos de dominio es el mínimo que satisface las decisiones vinculantes **y** las cuatro fronteras de fallo reales del producto. Cada uno se corresponde con una capacidad que el usuario percibe como independiente y que puede caer sola: buscar, descargar, importar y recomendar. Fusionar más (por ejemplo catálogo con audio) uniría fallos que el owner exige separar; separar más (metadata frente a búsqueda, o download frente a source) crearía adaptadores gemelos sin ninguna sustitución prevista.

Los dos puertos transversales son pequeños y están exigidos por decisiones explícitas: D-15 pide un patrón genérico de cuentas vinculadas, y D-43 obliga a que la reproducción no dependa de Last.fm.

## Consequences

### Positive
- El dominio es compilable y testeable sin ninguna red externa: los puertos se sustituyen por fakes.
- Una rotura de Spotify, la más probable, toca un módulo y degrada una capacidad (D-40).
- El cambio de calidad de origen (D-36) y el formato original (D-39) conviven sin contradicción.
- Añadir `LocalLibrarySource` (D-16) no toca catálogo, identidad ni reproducción.
- Los secretos tienen un único punto de custodia y un único modelo de exposición (D-29, D-42).

### Negative / trade-offs
- Seis contratos con una implementación cada uno: hay coste de indirección sin beneficio inmediato en v1. Se acepta porque cada uno está anclado a una decisión vinculante o a un aislamiento de fallo.
- Fusionar búsqueda y metadatos significa que, si algún día se quiere metadatos de otra fuente y búsqueda de YouTube Music, habrá que partir el puerto.
- La normalización en la frontera pierde datos de proveedor que podrían ser útiles; se mitiga con `payload_snapshot`, que a su vez ocupa espacio.
- `AudioSource` con capacidades booleanas es un contrato ligeramente más abstracto de lo que v1 necesita.
- El dominio depende de que cada adaptador sea disciplinado; hace falta una prueba de arquitectura que impida importar `integrations/*` desde el dominio.

## Qué queda abierto

1. **Protocolo real de Last.fm** (D-42): pendiente de `integration-researcher`. Puede cambiar la forma de `ExternalAccountProvider` (callback público, parámetro de estado firmado de un solo uso, §0.1).
2. **Política de actualización de yt-dlp/ytmusicapi** y si se acepta que yt-dlp descargue su solver EJS en runtime (DT-Q10). Va al ADR de stack/despliegue.
3. **Enriquecedores opcionales** de Downtify (género vía iTunes, letras vía lrclib, DT-Q9): no son puertos en v1; si entran, serán un `MetadataEnricher` con varias implementaciones, que sí lo justificaría.
4. **Fuente de géneros para los tiles de Browse** (residuo de D-13).
5. **Cuotas y pacing por proveedor** (cuántas peticiones por minuto contra YouTube Music con credencial de instancia compartida entre usuarios).
6. **Segundo `PlaylistImportProvider`** basado en la API oficial de Spotify: previsto por D-40, fuera de v1.

## Enmienda 2026-12-12 (D-462): ListenBrainz + MusicBrainz como segunda fuente del grafo, y mixes sin Last.fm vinculado

### E.1 Qué la dispara y qué decidió el owner

Se cumple el disparador de revisión «aparece un segundo proveedor de recomendaciones» (sección *Validation*). Desde
~2026-12-01 Last.fm exige Pro al dueño de la clave para todo salvo scrobbling, now playing y autenticación
(`docs/research/lastfm-pro-alternatives.md` §1; D-459). Decisiones del owner (D-459, D-462), que aquí no se reabren:

1. **Milestone (A), objeto de esta enmienda:** ListenBrainz + MusicBrainz como fuente **de instancia** del grafo
   (artistas similares, material por artista, etiquetas por artista, material por etiqueta), **sin cuenta de ningún
   usuario**.
2. **Milestone (B), posterior y fuera de esta enmienda:** vinculación por usuario a ListenBrainz (envío de escuchas,
   likes, emparejado con MusicBrainz). Aquí sólo se le reserva el hueco (E.7).
3. **Mixes para todos los usuarios con historial en Melora**, tengan o no Last.fm vinculado. **Deroga D-14.**
4. **Grafo: Last.fm primario con Pro; ListenBrainz de reserva** cuando la instancia está en `pro_required`.
5. **Nunca se mezclan puntuaciones de dos fuentes en una arista**; cada arista con su procedencia.
6. **Capacidad sin sustituto → estrategia «no disponible»**, nunca relleno silencioso (§5.4).

Todo lo marcado **[PROPUESTA]** es del arquitecto y lo decide el owner.

### E.2 Qué queda derogado o sustituido en este ADR

- **§2.4, último párrafo:** sin proveedor vinculado **no** se declara la capacidad no disponible. El historial propio
  de Melora aporta semillas y el grafo de instancia (Last.fm o ListenBrainz) hace la expansión. `NotLinked` sigue
  existiendo como error de las **señales por usuario** de un proveedor, no como puerta de la personalización.
- **§2, fila `RecommendationProvider`, y §6, fila «Mixes y recomendaciones»:** la cita a **D-14** queda sin efecto
  (no se editan por ser texto histórico).
- **§4, fila «Cadena multi-fuente con prioridad»:** deja de valer **para el grafo de recomendación**. Sigue valiendo
  para el audio (D-02: una sola `AudioSource`).
- No cambian §1, §2.1-2.3, §3 ni §5. La enmienda **aplica** §5.3 (`Forbidden` con motivo `pro_required`, que es el
  error 33), §5.4, §5.5 (credencial de instancia cifrada, sólo si se elige el token de E.5; no aplica, ver E.12) y §5.7 (límite y backoff
  por proveedor, compartido por la instancia).

### E.3 Cómo se aplican las reglas del owner al grafo

1. **[PROPUESTA] Selección por estado de la instancia, no por arista ni por artista:** una generación lee **una**
   fuente de grafo entera y el informe de generación registra cuál. Si `lastfm_instance_state` está en
   `pro_required`, ListenBrainz; si no, Last.fm. E.6 («sin vista») depende de esta regla.
2. **Pregunta para el owner:** qué pasa en una instancia **sin clave de Last.fm configurada**. Con la regla 1 tal
   cual, iría a un grafo de Last.fm vacío. Lo natural sería que contase como «Last.fm no disponible» y usase
   ListenBrainz, pero no he leído qué estados admite `lastfm_instance_state` (migración 0088).
3. **[PROPUESTA] Normalización de Labs:** el `score` de `similar-artists` es entero sin tope; el adaptador lo divide
   por el máximo de esa misma respuesta para darlo en 0-1. Queda dentro del adaptador y nunca se compara con un
   `match` de Last.fm (regla 5 del owner).
4. **Abierto, [PROPUESTA: no]:** si en `pro_required` se siguen leyendo las aristas de Last.fm cacheadas antes del
   1-dic. A favor del «no»: la regla 1 queda simple y comprobable, y una caché que no se puede refrescar envejece sin
   aviso. **Coste del «no»:** los artistas sin MBID (34 de 116 en la base del owner) pierden sus aristas cacheadas y
   se quedan sin grafo. Lo decide el owner.

### E.4 Condiciones de uso de ListenBrainz/MusicBrainz (`recommendation-providers-terms.md` §1.7, D-459.10)

- User-Agent del proyecto con la URL del repositorio (`providers/musicbrainz.py` ya valida el contacto en
  configuración).
- **1 petición/s por instancia**; MusicBrainz responde 503 + `Retry-After` al superarlo (medido).
- **Jitter** en los trabajos programados; **caché agresiva y compartida** entre usuarios (el grafo es de instancia).
- **Atribución** MusicBrainz/MetaBrainz visible donde se usen sus datos; las etiquetas son **CC BY-NC-SA**.
- **Labs** (`similar-artists`) puede desaparecer sin aviso: su caída degrada la capacidad «similares» de ListenBrainz
  (§5.6), no la generación entera.
- Registro del proyecto en MetaBrainz (plan Non-profit): lo hace el owner antes de publicar (D-462.4).

No sé si ListenBrainz y MusicBrainz comparten límite. **[PROPUESTA]** un limitador por servicio, cada uno a 1/s.

### E.5 Decisión abierta 1: de dónde sale el título del material por artista y por etiqueta

**Hecho medido** (`docs/research/listenbrainz-endpoints-medidos.md` §2 y §4): sin token, `lb-radio/artist` y
`lb-radio/tags` devuelven sólo `recording_mbid` (y artista/conteo), **sin título**. `top-recordings-for-artist`, que sí
trae `recording_name`, da **401** sin token. El motor trabaja por nombre (`artist_key`/`title_key`) y resuelve
candidatos en YouTube Music por artista + título, así que el título es imprescindible. Además la resolución exige hoy
**duración de Last.fm** (ADR-0038:63, DM-62), que en la reserva tiene que salir de otro sitio.

| Opción | Pros | Contras |
|---|---|---|
| **1. Lookup de grabación en MusicBrainz** (`/ws/2/recording/<mbid>`) con caché compartida `recording_mbid → (título, artista, duración)` | Sin cuentas; reutiliza el adaptador y la disciplina de `providers/musicbrainz.py`; la caché podría ser de larga vida y la grabación de MusicBrainz suele traer duración, lo que cubriría la de ADR-0038:63 (**ninguna de las dos cosas medida**) | 1 petición/s: un artista con 20 pistas cuesta ~20 s la primera vez; compite con la resolución canal→MBID por el mismo límite; `lb-radio/artist` es **muestreo por popularidad, no un top ordenado**, así que aun con título no equivale a `artist.getTopTracks` |
| **2. Token de ListenBrainz de instancia**, configurado por el admin como la clave de Last.fm (cifrado, §5.5) | Abriría `top-recordings-for-artist`: top ordenado **con título y duración** (`length`) en una llamada | **No verificado** que el token lo abra; exige que alguien tenga una **cuenta** de ListenBrainz, en tensión con «sin cuenta de ningún usuario» (D-462.1); un secreto más que custodiar; si el admin no lo configura, la capacidad cae igual; no cubre el material por etiqueta |
| **3. Material por artista de otra fuente ya integrada** (pistas del artista en el catálogo de YouTube Music que Melora ya consulta) | Ya trae título y es reproducible | D-459.9 descarta `related`/radio de YouTube Music por no sumar volumen con riesgo de bloqueo de IP; el razonamiento probablemente se extiende a esto, pero la decisión literal es más estrecha; mezcla dos fuentes en una capacidad; no cubre el material por etiqueta |

**[PROPUESTA] Opción 1 como base**, con el token de la opción 2 como **mejora opcional** si el admin lo configura y se
verifica antes que abre `top-recordings`. El material por etiqueta sólo tiene la opción 1. La opción 3, no, por el
riesgo que motivó D-459.9; si el owner considera que D-459.9 no la cubre, es la más barata. Lo decide el owner.

**Por medir antes del plan:** el POST de metadatos de ListenBrainz (resolución de títulos **por lotes**, citado en la
investigación como inferido, no medido). Si funciona sin token, sustituye a la opción 1 con coste mucho menor y cambia
el balance de la tabla.

**Medido después (orquestador, 2026-12-12; `listenbrainz-endpoints-medidos.md`):** `/1/metadata/recording/` responde
**sin token**, en GET y en POST, con `recording.name` y, no siempre, `recording.length`, indexado por
`recording_mbid`. Es una **opción 1b**: títulos por lotes en ListenBrainz, con el lookup de MusicBrainz por grabación
como respaldo para la duración que falte. Y un riesgo nuevo para todas las opciones que usan `lb-radio`: con el rango de
popularidad completo, la muestra de Led Zeppelin fueron un ensayo y un directo pirata.

### E.6 Decisión abierta 2: cómo se guarda el grafo de dos fuentes

Hoy el motor lee por SQL `lastfm_similar_artist`, `lastfm_artist_cache`, `lastfm_artist_top_track`,
`lastfm_artist_tag`, `lastfm_tag_top_track` y `lastfm_track_duration`
(`personalization/generation_snapshot_store.py:61-96`, `candidate_memory_store.py:53`). No he leído el esquema de esas
tablas: lo que sigue sobre claves y purga es **inferido, no verificado**.

| Criterio | A. Columna `source` en las tablas existentes | B. Tablas paralelas `listenbrainz_*` (con o sin vista común) |
|---|---|---|
| Migración | Añadir columna con defecto `lastfm` y, previsiblemente, incluir `source` en la clave primaria; toca tablas con datos del owner | Sólo `CREATE TABLE`; las tablas de Last.fm no se tocan |
| Lectura del motor | Un `WHERE source = :fuente` en cada consulta del *snapshot* | Elegir el juego de tablas por fuente, o una vista `UNION ALL` con procedencia |
| Purga de instancia de Last.fm (ADR-0014:419) | `DELETE … WHERE source = 'lastfm'` en cada tabla; un olvido borra o conserva datos de la otra fuente | Se vacían las tablas `lastfm_*` sin tocar ListenBrainz (no he comprobado cómo purga hoy el código) |
| Licencias distintas (ToS de Last.fm frente a CC BY-NC-SA) | Mezcladas en la misma tabla | Separadas por tabla |
| Copias de seguridad (`tests/integration/test_backup_table_classification.py`, `DATA_IN_DUMP`) | Nada nuevo que clasificar | Cada tabla nueva se añade a la lista (la prueba falla si falta, que es lo que se quiere) |
| Nombres | Tablas `lastfm_*` con filas que no son de Last.fm | Nombres que dicen la verdad |
| Tamaño | Igual: los datos son los mismos | Igual |
| Forma de cada fuente (MBID, `score` normalizado, material por etiqueta probablemente sin peso comparable) | Columnas que sólo usa una fuente quedan nulas | Cada tabla con su forma |

**[PROPUESTA] B, tablas paralelas por proveedor, sin vista en la primera pieza**: si se acepta E.3.1, una generación
lee una sola fuente y la vista no aporta. Pesan más la purga de instancia segura, la separación de licencias y no
reescribir claves de tablas con datos. Lo decide el owner.

Independiente de A/B: hará falta una caché compartida `recording_mbid → título` (E.5) y reutilizar
`artist_provider_ref` (provider `musicbrainz`) para artista → MBID; en la base del owner hay 82 de 116 artistas con
MBID (D-462), y **un artista sin MBID no tiene grafo de ListenBrainz** (capacidad no disponible para esa semilla,
nunca relleno).

### E.7 Puertos: realidad actual y lo que cambia

**Realidad del código (medido, research §5.2):** el puerto del worker es `SignalGateway.read(method, params)` con la
forma de la API de Last.fm (`worker/signal_reader.py:121-124`), no el contrato por señales de §2.4. El grafo se lee
por SQL de tablas `lastfm_*`.

**[PROPUESTA]** Separar el grafo de las señales, porque el grafo es de instancia y las señales son por usuario:
- `MusicGraphSource` (instancia): similares con peso 0-1, material por artista, etiquetas por artista, material por
  etiqueta, y las capacidades declaradas. Implementaciones: Last.fm, ListenBrainz+MusicBrainz. La resolución
  nombre → MBID vive **dentro** del adaptador de ListenBrainz; el motor nunca ve MBID.
- Las señales por usuario siguen como hoy (Last.fm + historial local). El hueco para **(B)** es una segunda
  implementación de señales por usuario y un segundo `ExternalAccountProvider` (§3); no se diseña aquí.

### E.8 La puerta `lastfm_link = linked` en el código (medido)

Seis sitios: `personalization/generation_report.py:55`, `generation_state_store.py:57` y `:85`,
`mix_publisher_store.py:70`, `radio_request.py:63`, `recommendation_store.py:27`. D-462.2 abre los **mixes**.
**Pregunta para el owner, sin decidir aquí:** si la radio (`radio_request.py:63`) y las recomendaciones
(`recommendation_store.py:27`) se abren igual para quien no tiene Last.fm vinculado.

Además de la puerta, otras dos reglas impiden «mixes con sólo historial» y quedan afectadas por D-462.2:
ADR-0014:304 («el aporte local … no genera expansión por sí mismo») y ADR-0035:35 («prerrequisito duro: al menos una
señal de Last.fm guardada»).

### E.9 ADR afectados (pendientes de enmienda; no se editan aquí)

- **ADR-0014:** líneas 61 (`NotLinked` del puerto), 262 (fila «No vinculado → `insufficient`/`not_linked`, D-14»),
  270, 304, 384, 405, 419 (purga de instancia → `not_linked` para todos), 426 («Sin proveedor vinculado: no
  disponible»), 457.
- **ADR-0035:35:** prerrequisito duro de una señal de Last.fm.
- **ADR-0038:63:** la resolución de candidatos exige duración de Last.fm (DM-62); afecta a la reserva (E.5).
- **ADR-0009:** 202-203 (`account.link_changed` recarga personalización) y 215 (`reason_code = not_linked` dentro de
  `insufficient`).
- **ADR-0003:** 75 (Personalization cita D-14) y 202 (residuo «qué muestra Home sin Last.fm»).
- **ADR-0012:401:** la desvinculación invalida mixes y pasa a `not_linked`; con D-462.2 desvincular ya no debería
  dejar al usuario sin mixes.
- **Sólo vistos por búsqueda, sin puerta de generación en las líneas encontradas:** ADR-0034 (sus `linked` son guardas
  de scrobbling y love) y ADR-0033 (estado del vínculo). ADR-0038: ninguna coincidencia para `linked`/`vinculad`
  salvo la línea 94 (la copia de un mix no se purga al desvincular).
- **Coincidencias no leídas** (líneas largas que la búsqueda omite): ADR-0014:9, 11, 91, 515, 516; ADR-0011:153;
  ADR-0012:449; ADR-0044:901.

### E.10 Riesgos

- Labs sin garantía: si `similar-artists` desaparece, la reserva se queda sin similares (estrategias no disponibles).
- 1 petición/s compartida con la resolución canal→MBID: el primer llenado del grafo será lento; hay que acotarlo y
  hacerlo visible, no esconderlo.
- El material de `lb-radio` no es un top: los mixes de la reserva pueden sonar distintos de los de Last.fm.
- Abrir mixes sin vínculo cambia mensajes de UI que hoy dicen «Vincula Last.fm» (ADR-0009, ADR-0014).

### E.11 Lo que decidió el owner sobre esta enmienda (D-463, 2026-12-12)

Sustituye a las PROPUESTAS de arriba donde no coinciden:

- **E.3.1 sustituida:** no se elige **una** fuente por generación. **Cada proveedor que funcione aporta** sus similares
  y su material y el mix combina lo de todos; cada dato guarda su proveedor y las puntuaciones de proveedores
  distintos **nunca se suman** entre sí. Esto sustituye también a D-462.3 («Last.fm primero, ListenBrainz de
  reserva»). Cómo se combinan en el motor lo fija el plan.
- **E.3.4 aceptada:** las aristas de Last.fm guardadas no se leen mientras falte Pro; no se borran.
- **E.5: opción 2, token de ListenBrainz de instancia** configurado por el admin, cifrado (§5.5) (corregido por D-464.1, ver E.12). **Verificado** por el
  owner: abre `top-recordings-for-artist` (1480 grabaciones ordenadas, con título y duración, para Led Zeppelin).
  Sin token configurado, ListenBrainz no está funcionando para el material por artista.
- **E.6 sustituida: almacenamiento unificado** para todos los proveedores, con el proveedor como parte de cada dato,
  y no tablas paralelas. El diseño concreto (y cómo se migran los datos de las tablas `lastfm_*`) lo fija el plan.
- **E.8:** la radio y las recomendaciones se abren igual que los mixes; ninguna de las seis puertas exige ya Last.fm
  vinculado.
- **E.3.2:** una instancia sin clave de Last.fm no tiene ese proveedor funcionando; los mixes salen de los demás.

### E.12 Plan y D-464 (2026-12-12)

Diseño: `docs/plans/listenbrainz-graph-provider.md`. Sustituye a lo anterior de esta enmienda donde no coincide.

- **Token de ListenBrainz (D-464.1, corrige D-463.1):** variable de entorno `MELORA_LISTENBRAINZ_TOKEN`, como la clave de
  Last.fm, en `api` y `worker`. No hay secreto nuevo en la base (ni tabla, ni formulario, ni `PUT`/`DELETE`), así que
  **§5.5 no aplica** y quedan sin efecto las citas a §5.5 de E.2 y E.11. Vacía o ausente: no se pide el material por
  artista de ListenBrainz y lo demás de ListenBrainz sí. Forma inválida: el proceso no arranca y el mensaje nombra la
  variable, nunca el valor. El token nunca va a un log, un `repr`, una excepción, una respuesta HTTP ni una fila de
  auditoría. Copias y traslado no le afectan: viaja con el compose (plan §1.7).
- **Regla de lectura (D-464.2, sustituye a E.3.4 para ListenBrainz):** toda lectura del motor se limita a los proveedores
  legibles, y lo de un proveedor no legible ni se lee ni se borra. **Last.fm** se lee sólo si funciona: sin Pro no se lee
  nada suyo (aristas, material por artista, etiquetas, material por etiqueta, duraciones); sigue guardado y vuelve a
  leerse con Pro. **ListenBrainz** se lee siempre en lo guardado no caducado, funcione o no el servicio; su salud sólo
  decide qué se pide (plan §1.1, §1.3).
- **Esquema unificado (D-463.2):** las tablas del grafo `lastfm_*` pasan a `graph_*` con columna `provider` en la PK; el
  detalle y las dos migraciones están en el plan §1.1.
- **Atribución (D-464.3):** el detalle de un mix de género lleva la línea de atribución de ListenBrainz/MusicBrainz
  (etiquetas CC BY-NC-SA) cuando ListenBrainz figura `active` en `/me/recommendation-providers`; la pantalla de
  ListenBrainz del Perfil la lleva siempre (plan §1.8). Mostrarla de más no infringe la licencia; de menos, sí. Aplica E.4.
- **Puertas (E.8):** son siete, no seis: las seis de E.8 más `readiness_store.py:154`. Se quitan todas (plan §1.9).

## Validation / revisit trigger

Se revisa si:
- aparece una segunda fuente de audio real (lossless o local), que convertiría la cadena única en una cadena con selección y obligaría a definir prioridad;
- Spotify rompe el mecanismo sin credenciales de forma permanente, lo que promovería la API oficial a proveedor principal;
- se necesita una fuente de metadatos distinta de la de búsqueda, lo que partiría `MusicCatalogProvider`;
- aparece un segundo proveedor de recomendaciones, lo que validaría o refutaría la forma "por señales" del puerto;
- alguna prueba de arquitectura detecta que el dominio ha empezado a depender de un adaptador.
