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

Si el usuario no tiene proveedor vinculado, el puerto devuelve `NotLinked` y la capacidad se declara **no disponible** para ese usuario (D-14). No hay fallback a "recomendaciones solo locales".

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
| Cadena multi-fuente con prioridad, "secondary provider", "archive mirror" | D-02 fija **una** fuente en v1. Un motor de fallback entre fuentes sin segunda fuente real es complejidad especulativa; la UI se ajusta (UI-Q42). |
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

## Validation / revisit trigger

Se revisa si:
- aparece una segunda fuente de audio real (lossless o local), que convertiría la cadena única en una cadena con selección y obligaría a definir prioridad;
- Spotify rompe el mecanismo sin credenciales de forma permanente, lo que promovería la API oficial a proveedor principal;
- se necesita una fuente de metadatos distinta de la de búsqueda, lo que partiría `MusicCatalogProvider`;
- aparece un segundo proveedor de recomendaciones, lo que validaría o refutaría la forma "por señales" del puerto;
- alguna prueba de arquitectura detecta que el dominio ha empezado a depender de un adaptador.
