# M27 · Carátulas: BlurHash, portada servida por Melora y tamaños

Fecha: 2026-10-25, revisada el mismo día tras la revisión de diseño (`docs/quality/m27-design-review.md`)
y la auditoría de diseño (`docs/quality/m27-design-audit.md`); qué cambió y dónde, en la última sección.
Decisiones del owner: **D-245**, **D-246**, **D-247** (al final de `docs/discovery/open-questions.md`) y
las respuestas a O2 y O3 (al final). Diseño base: **ADR-0007**, con las enmiendas que fija esta
especificación (§4) y que escribe la pieza A1. Análisis y medidas en los que se apoya, sin repetirlos:

- `docs/discovery/artwork-adr-vs-code.md`: dónde va la carátula (fichero:línea), traductores que
  pierden `thumbnails`, enmiendas propuestas, tickets, tiempo real y troceado inicial;
- `docs/discovery/artwork-loading-proposal.md`: recorrido aprobado (D-246);
- `docs/discovery/artwork-thumbnail-measurement.md`: formato del sufijo, bytes y tiempos;
- `docs/discovery/artwork-size-inventory.md`: 33 sitios, escalera y §7 de tableta (D-247);
- `docs/discovery/artwork-placeholder-research.md` §6: parámetros del brillo y accesibilidad.

Esta especificación **no re-decide** lo que el owner ya decidió: lo concreta y lo reparte en piezas.
Las decisiones técnicas que el orquestador delega en el arquitecto van en §4 con su motivo
(**[DA-n]**). Lo que necesita al owner está en «Preguntas para el owner» y no bloquea ninguna pieza.

Nombres: las condiciones C7 y C8 de la auditoría se citan como **Aud-C7** y **Aud-C8**, para no
confundirlas con las piezas de cliente C7 y C8.

---

## 0. Hechos de partida (medidos el 2026-10-25 sobre `main` en `22fb33f`; revisión en `7d1bbcd`)

Servidor:
- Última migración: **`0038_download_scheduler_worker_grants`**. La de M27 es **`0039`**.
- Ninguna tabla tiene `artwork_id` ni URL de origen (`0006_catalog.py:143-229`, `0029_external_library.py:57-59`).
- `"artwork": None` sale de un solo sitio para toda fila de TrackList (`interfaces/http/track_row.py:537`,
  `track_object_body`) y de los resúmenes de `routes/catalog.py:185/199/388`, `routes/search.py:129/141`,
  `routes/library.py:242/264` y `routes/playlists.py:286`. No hay más sitios en `src/melora` (revisión).
- `track_object_body` (`track_row.py:507-537`) está documentado como «nada de este cuerpo depende del
  solicitante» (ADR-0011 §8). Con un ticket por sesión dentro deja de ser cierto (R-M6, §1.6).
- Los siete traductores de `providers/youtube_music.py` descartan `thumbnails` (análisis §2).
- `MediaResource.ARTWORK` existe (`media/ticket.py:63`). **La firma del ticket cubre el perfil**
  (`prf`, `ticket.py:149`) y hay un motivo `PROFILE_MISMATCH` (`:73`). `verify_media_ticket` comprueba
  `res` (l. 200) **antes** que `prf` (l. 204). Afecta a [DA-1] y a Aud-C8.
- `media/session_liveness.py` existe y devuelve `SESSION_NOT_ALIVE` (Aud-C7).
- `authorize_audio_request` es la única guarda equivalente a sesión en `session_enforcement.py:120`,
  `capability.py:115-123` y `permission_enforcement.py:87`; AT-6 está en
  `tests/architecture/test_session_enforcement.py:270-288` y la identifica **por identidad**
  (`authorize_audio_request in calls`): hay que convertirlo en un conjunto.
- **La API es un solo proceso**: `uvicorn.Config` sin `workers` (`entrypoints/api_entrypoint.py:124`) y
  sin `command` en compose. Todo lo que esta spec llama «de la instancia» (limitadores, registro de
  interés, *single-flight*) vive en ese proceso. **Si algún día se añaden `workers`**, esas piezas pasan
  a ser por proceso y hay que revisar §1.9, §1.10 y [DA-5]; queda escrito en A1.
- Motor de la API: pool por defecto (5 + 10) y `READ COMMITTED` (`data/engine.py:46-52`). Las rutas
  cierran `engine.connect()` antes de construir el cuerpo (`catalog.py:522-560`), así que «antes de
  serializar» queda fuera de la transacción.
- Bucles de fondo de la API: el precedente es `bulk-drainer`, que arranca en el *lifespan*
  (`interfaces/http/app.py:288`). Los de M27 siguen ese patrón; **el worker no interviene**, salvo lo
  que se dice en S2.
- `GET /api/v1/server` es público y está exento de la puerta de versión (`app.py:176`,
  `client_version_gate.py:30`). Ahí se publican los perfiles, que no son secretos.
- El 429 de YouTube Music que se trata hoy es el de la API (`providers/youtube_music.py:173`,
  `RateLimited`), y el freno de M15 es de descargas. El freno de búsqueda y catálogo quedó fuera de M15
  (`m15-queue.md` §11).
- **Límites existentes que acotan M27:** la búsqueda externa, **60 por usuario y minuto**
  (`interfaces/http/external_search.py:71`, con `RefreshSessionRateLimiter`, `:28-33`); el login, 5/min
  por IP y 10/h por cuenta (`app.py:179-185`). Ninguno limita cuántas sesiones vivas tiene un usuario.
- No hay biblioteca de imagen en `pyproject.toml:14-32`; `httpx` sí está (`:32`).
- **Por verificar en S3:** que el `httpx` instalado admite la extensión `sni_hostname` (desde 0.23).
- Entorno: `MELORA_ENVIRONMENT` se pasa a `api` y `worker` desde el bloque común de
  `MeloraServer/docker-compose.yml:37`; `Settings.is_development` lo lee (`platform/config.py:116-149`).
  Una variable nueva sólo llega al contenedor si se declara ahí.

Medido con portadas reales (`artwork-thumbnail-measurement.md`):
- El sufijo va tras el último `=`: `=w32-h32-l90-rj` (álbum) y `=w32-h32-p-l90-rj` (artista). ~1,1 KB en JPEG.
- 32 px en frío: mediana de 109 ms y p90 de 118 ms; sondas sueltas, 150-250 ms. Con la conexión abierta, ~31 ms.
- El proveedor no amplía: si se pide más que lo nativo, da lo nativo. Cero 429 en ~150 peticiones.

Cliente (C0, **hecha en esta especificación**; no es pieza):
- Los parsers de `artwork` son tolerantes: `catalog_responses.dart:824` y
  `library_saves_repository.dart:776` (`value is String ? value : null`), igual que el de `thumbnail` en
  `downloads_responses.dart:409`. **Un objeto da `null` sin romper.** Ningún `as String?` sobre
  `artwork` en `lib/`.
- Discriminadores por presencia de clave: `search_responses.dart:202` (`video_id` o `browse_id` ⇒
  externo) y `:408` (`track` ⇒ fila del catálogo), los dos con `containsKey` de primer nivel. Regla para
  todas las piezas: **el objeto `artwork` no añade `video_id`, `browse_id` ni `track` en ningún nivel
  donde se discrimine**, y no se quita ninguna de esas claves de donde ya están.
- `downloads_responses.dart:146` es `RequestDownloadResponse`, lee `json['track']` con `is Map` y **no
  discrimina** (comprobado en la revisión; ya no es un «por verificar»).
- `downloads_responses.dart:591-603` (`hasSameContentAs`) compara campo a campo y avisa en su comentario
  de que todo campo nuevo hay que añadirlo (R-M5, C1b).
- `realtime_events.dart:117-120`: un evento SSE de nombre desconocido da `null` y se descarta, así
  que `artwork.changed` es seguro para el cliente instalado. Tope de 64 KiB para los eventos que no son
  `downloads.*` (`sse_parser.dart:23`, `:31-34`).
- `downloads_responses.dart:601` compara `thumbnail` por igualdad: se sigue mandando `thumbnail: null`.
- **El modelo de la maqueta está muy extendido:** `Artwork(` se construye en 21 sitios de 27 ficheros,
  `placeholderGradient`/`placeholderInitials` se usan 24 veces y `ArtworkImage(` 33. El dominio sólo
  lleva `String artworkId` (`domain/track.dart:253/274`), y las pantallas obtienen el `Artwork` con
  `artworkFor: (id) => Artwork(id: id)` (`catalog_artist_screen.dart:214`) o del catálogo de la maqueta
  (`artist_screen.dart:95`). Por eso C1a es aditiva y hay piezas de cableado (§3.1, R-H3).
- **Por verificar en C1h:** que el parser del *handshake* (`handshake_repository.dart`) ignora las claves
  nuevas de `/api/v1/server`.
- La portada del reproductor es `min(ancho, alto)`, sin tope (`player_screen.dart:161`).

---

## 1. Servidor: qué construir

### 1.1 Del proveedor al dominio (S1a, S1b)

- Tipo nuevo `ImageRef{url, width, height}` en `providers/catalog.py`, y un campo
  `images: tuple[ImageRef, ...]` en `AlbumRef`, `ExternalArtistRef`, `AlbumDetail` y `ArtistPage` (S1a), y
  en `CandidateTrack`, la pista de género y `SongDetails` (S1b). Se rellena en los siete traductores del
  análisis §2.
- **Normalizador versionado**, `artwork_url_normalizer_version = 1`, con **un único parser**
  (`httpx.URL`), el mismo que usa el descargador de S3 (M2):
  - sólo `https`;
  - host en la lista permitida; se rechazan las IP literales y el `userinfo`;
  - se quita la consulta;
  - se corta tras el último `=`.

  `source_url_canonical` es lo que queda **más** el tipo (`cover`/`artist`), porque el sufijo de
  artista lleva `-p`.
- **Por medir en S1b (primer punto del informe):** qué host y forma trae `get_song_details`
  (`videoDetails.thumbnail`).
  - Si es `i.ytimg.com` (vídeo, 16:9, sin sufijo reescribible): se toma la mayor de la lista como
    portada y la menor como miniatura, sin reescribir, y el decodificador recorta al centro en cuadrado.
  - Si el host no está en la lista permitida, la pista queda sin imagen propia y cae por la cadena
    (§1.6).

### 1.2 Migración `0039_artwork` (S2)

`artwork`:
- `id uuid` (aleatorio, `uuid4`; ver R-M2 en §1.5);
- `content_hash text NULL`, con **índice único parcial** `WHERE content_hash IS NOT NULL` y
  `CHECK (content_hash ~ '^[0-9a-f]{64}$')`;
- `mime_type`, `width`, `height` y `byte_size`, los cuatro nullable;
- `kind` (`_ARTWORK_KINDS = ("cover", "artist")`; `generated_mosaic` llega con los mosaicos);
- `persistence` (`_ARTWORK_PERSISTENCE = ("temporary_ttl", "persistent")`, por defecto `temporary_ttl`);
- `state` (`_ARTWORK_STATES = ("pending", "available", "failed", "missing", "permanently_unavailable")`);
- `blurhash text NULL` (`CHECK char_length BETWEEN 6 AND 64`) y `blurhash_computed_at`;
- `first_seen_at` y `last_accessed_at`. **Sin `expires_at`** (R-L2): la caducidad es
  `last_accessed_at + artwork_ttl` y se deriva en la consulta de desalojo, por el mismo motivo por el que
  se quita `local_storage_reference`;
- `fetch_attempts int`, `next_attempt_at` y `fetch_claimed_until NULL` (lease);
- `evicted_at NULL`;
- `merged_into_id uuid NULL`, con FK a `artwork` y `CHECK (merged_into_id <> id)`: el alias del colapso
  por hash de ADR-0007 §1. La invariante «un alias nunca es destino de otro alias» es entre filas, no
  cabe en un `CHECK`: la mantiene la transacción del colapso (§1.5) y la prueba T1.

`artwork_source`:
- `id` y `artwork_id` FK **`DEFERRABLE INITIALLY DEFERRED`** (lo necesita el `upsert` sin huérfanas de
  §1.5);
- `provider` y `source_url_canonical`, con **único `(provider, source_url_canonical)`**;
- `url_normalizer_version` e `ingest_profile_version`;
- `fetched_at`, `last_verified_at`, `http_etag` y `state`.

Referencias, `uuid NULL` con FK `ON DELETE RESTRICT` (la fila `artwork` no se borra nunca):
`artist.artwork_id`, `album.artwork_id`, `track.artwork_id`, `followed_external_artist.artwork_id` y
`saved_external_album.artwork_id`. **No** `playlist.artwork_id`: la portada subida está fuera de v1 (D-10).
Las referencias pueden apuntar a un alias; quien las lee lo resuelve (§1.6, §1.11).

- Enums de dominio en Python, `ArtworkKind`, `ArtworkPersistence` y `ArtworkState`, con sus tuplas
  literales en `_PINNED` (`tests/architecture/test_enums_match_check_constraints.py`).
- Se omite `local_storage_reference` del ADR: la ruta se deriva de `content_hash` (ADR-0004 §3), y una
  columna que repite un dato derivable sólo puede desincronizarse.
- Permisos: `melora_app` con `SELECT, INSERT, UPDATE` en las dos tablas, sin `DELETE`. **El worker no
  recibe nada**, salvo que el primer punto del informe de S2 demuestre que la materialización (M11)
  corre en el worker. En ese caso recibe, por columnas como en 0038, `INSERT` en
  `artwork`/`artwork_source` y `UPDATE (artwork_id)` en `track`/`album`/`artist`.
- Ninguna tabla nueva referencia `app_user`, así que no cambia el `TRUNCATE` de
  `test_owner_bootstrap.py`. Batería **completa**.

### 1.3 Cliente HTTP de imágenes, anti-SSRF (S3)

Va en el módulo Media y no usa Pillow. Son las reglas de ADR-0007 §3, concretadas con M1, M2 y L4 de la
auditoría:
- **Hosts permitidos:** `yt3.googleusercontent.com`, `lh3.googleusercontent.com`, `yt3.ggpht.com` y,
  según lo que mida S1b, `i.ytimg.com`. Sólo `https` y el puerto 443. URL con IP literal o con
  `userinfo`: rechazada.
- **Origen de la URL:** **siempre** un `ImageRef` del proveedor, nunca una petición del cliente.
- **DNS, por lista de permitidas y no de prohibidas (M2):** resolución propia con `getaddrinfo`; una
  dirección vale sólo si `ipaddress.ip_address(x).is_global`, **después** de desenvolver
  `ipv4_mapped`, `sixtofour` y `teredo` y comprobar también la IPv4 embebida (y NAT64 `64:ff9b::/96`,
  `64:ff9b:1::/48`). **Si falla cualquiera de las direcciones devueltas, se rechaza el host entero**, y
  se conecta sólo a una que haya pasado. Así quedan fuera, sin enumerarlas, la IPv4 mapeada y la
  compatible, 6to4, Teredo, `fec0::/10`, `100::/64`, `2001:db8::/32`, `0.0.0.0/8`, `192.0.0.0/24`,
  `198.18.0.0/15`, TEST-NET, `240.0.0.0/4`, la difusión y los metadatos (`169.254.169.254`, `fd00:ec2::254`).
- **Conexión fijada a la IP comprobada (L4):** con la extensión `sni_hostname` o, si S3 la encuentra más
  limpia, con un `AsyncNetworkBackend` de httpcore que resuelva y valide en `connect_tcp` (cubre solo las
  redirecciones). En cualquiera de las dos: `verify` **nunca** a `False`, cabecera `Host` explícita,
  IPv6 entre corchetes. Así una segunda resolución no cambia el destino (*DNS rebinding*).
- **Redirecciones:** se siguen a mano, 3 como mucho, y cada salto vuelve a pasar por host y DNS.
- **Entorno:** `trust_env=False` (sin proxies del entorno), sin cookies y sin más cabecera propia que
  un `User-Agent` fijo y `Accept-Encoding: identity`.
- **Topes (M1):** corte duro en **64 KiB** para la miniatura y **2 MiB** para la portada, contados sobre
  los **bytes ya decodificados** (`iter_bytes`). Se rechaza una respuesta con un `Content-Encoding`
  distinto de `identity`, y se rechaza pronto si `Content-Length` supera el tope. El `Content-Type` tiene
  que ser `image/*`, y el decodificador lo confirma después.
- **Tiempos:**
  - portada: 2 s para conectar y 5 s para leer;
  - miniatura en línea: lo que quede del presupuesto de [DA-2];
  - miniatura en segundo plano: 2 s.
- Para las pruebas, la lista permitida (y el resolutor) se pueden inyectar **sólo en el constructor**.
  Nunca por configuración de producción.

### 1.4 Decodificador seguro y BlurHash (S4a)

Las dependencias las fija A2a (Pillow; BlurHash en paquete o propio). Dónde corre, [DA-7].
- `Image.open(..., formats=["JPEG", "PNG", "WEBP"])`, para que no se cargue ningún otro decodificador (M4).
- `Image.MAX_IMAGE_PIXELS = 4_000_000`, y `DecompressionBombWarning` se convierte en error.
- Las dimensiones se leen de la cabecera **antes** de decodificar. Se rechaza lo que pase de 2000 × 2000
  (128 × 128 en la miniatura).
- Se rechazan las imágenes animadas y las de varias páginas.
- Se rechaza la imagen si el formato detectado no coincide con el `Content-Type`. **La extensión del
  original sale del formato detectado**, nunca del `Content-Type` ni de la URL (L5).
- BlurHash de **4 × 3 componentes** (28 caracteres), calculado sobre la miniatura reducida a 32 px.
- Los derivados se recodifican, así que el EXIF no pasa a ellos. **El `original` nunca se sirve al
  cliente**: sólo los derivados (§1.7).
- **Toda operación de Pillow** (miniatura, portada con su hash, derivados) pasa por **un único**
  ejecutor acotado, `image_cpu`, fuera del bucle de eventos ([DA-7]). Nadie llama a Pillow directamente.

### 1.5 La ingesta en dos pasos (S4b1, S4b2, S5a, S5b)

**El limitador de hosts (S4b1)** es el `ImageHostLimiter` de [DA-5]. Expone «¿hay hueco **ahora**?»,
además de «espera hueco», porque la espera acotada no espera si no lo hay (§1.9).

**Paso 1, de la miniatura al BlurHash (S4b2).**
- **`upsert_sources(refs) -> {url_canonical: artwork_id}` sin huérfanas (R-M2):**
  - la entrada se **deduplica** por `(provider, source_url_canonical)` antes de la sentencia (un mismo
    álbum sale en varias filas de una respuesta);
  - en **su propia transacción de escritura**, corta, nunca dentro de una de lectura `READ ONLY`
    (m19) ni de la transacción de la ruta;
  - una sentencia con CTE que inserta primero en `artwork_source` con un `uuid4` nuevo
    (`ON CONFLICT (provider, source_url_canonical) DO NOTHING RETURNING artwork_id`) y crea la fila
    `artwork` **sólo** para las fuentes que se insertaron; la FK diferida (§1.2) lo permite;
  - una segunda sentencia relee las que chocaron. Dos peticiones simultáneas con la misma URL nueva:
    la segunda espera al índice único de la primera y no crea nada.
  - Por qué no un id determinista (`uuid5` de la URL): haría el id calculable desde una URL pública, y
    con él se podría preguntar a la renovación y a la ruta de bytes si alguien ha visto esa carátula sin
    llegar a verla uno mismo. Es el canal de L3, afinado.
- **Las miniaturas no tocan la base de datos al terminar (R-M1):** para cada fila sin `blurhash`, pide la
  miniatura reescribiendo el sufijo, la decodifica en `image_cpu` y **devuelve** el BlurHash en memoria;
  la imagen se descarta sin tocar disco.
  - Un **escritor único** guarda los BlurHash en **un** `UPDATE` por lote, cada 250 ms o al llenarse
    50. Ninguna miniatura pide una conexión del pool.
- *Single-flight* por `artwork_id` en la instancia.
- **Cola de segundo plano acotada (M5, R-M1):** como mucho **2000** miniaturas pendientes en la
  instancia; al llenarse **se descarta la más antigua**. No se pierde nada: el paso 2 calcula el
  BlurHash desde la portada.
- Al guardar el lote, avisa con `notify_artwork_changed(conn, ids)` de `media/artwork_notify.py`, que es
  de esta pieza y es **el único sitio** que hace `NOTIFY melora_artwork` (ver S11a).
- Si falla, la fila se queda sin BlurHash y el paso 2 lo vuelve a intentar. Un fallo de la miniatura no
  consume intentos de la portada.

**Paso 2, la portada buena (S5a).** Bucle `artwork-fetcher` del *lifespan*:
- **Reclamación** (condición `reclamable`, la misma que usa el *fetch-through* de §1.7): filas con
  `state IN ('pending','failed') AND merged_into_id IS NULL AND next_attempt_at <= now() AND
  (fetch_claimed_until IS NULL OR fetch_claimed_until < now())`, ordenadas por `last_accessed_at DESC`,
  con `FOR UPDATE SKIP LOCKED` y una lease de 60 s, en una transacción corta que **se cierra antes de
  descargar**. Una sola descarga aunque coincidan el bucle y el *fetch-through*.
- **Cuándo corre:** se despierta en cuanto termina un paso 1, y si no, cada 10 s. Descarga por el cupo
  de portadas de [DA-5].
- **Qué pide:** el perfil de ingesta, `=w1280-h1280-l90-rj`, o `=w1280-h1280-p-l90-rj` para artistas
  (D-247.1 y D-247.4). Si la fila no tiene BlurHash, lo calcula también desde esta imagen.
- **Presupuesto de disco antes de publicar (M3):** si publicar el original dejaría el uso por encima de
  `artwork_storage_budget`, o el volumen por debajo de `artwork_min_free_bytes` (por defecto 1 GiB), la
  fila **no se publica**: `next_attempt_at = now() + 30 min`, sin consumir un intento, y un aviso en el
  registro. S12 añade, antes de negarse, un desalojo LRU de un lote en el momento.
  - El uso se cuenta como `SUM(byte_size) × 2` de las filas con bytes: el original más sus derivados
    WebP, que se estiman ≤ el original. S7b mide la proporción real sobre las 13 pistas reales y la
    pone en su informe; si pasa de 1, se cambia el factor.
  - Si las `persistent` pasan del 80 % del presupuesto, aviso en el registro: el LRU no puede liberarlas.
- **Dónde lo deja (L5):** en un temporal **del mismo sistema de ficheros** que el destino, con nombre
  aleatorio y `O_EXCL`, que se publica con `rename` en
  `/data/media/artwork/<h[0:2]>/<h>/original.<ext>`. Al arrancar, un barrido borra los temporales
  huérfanos.
- **Reintentos** con espera creciente: 1 min, 5 min, 30 min, 2 h y 12 h. Tras 6 intentos, o tras 2
  `404` seguidos en todas sus fuentes, la fila pasa a `permanently_unavailable`. Al terminar (bien, o
  definitivamente mal), avisa con `notify_artwork_changed`.

**El colapso por hash (S5b).** Si `content_hash` ya existe en otra fila, **en una transacción**:
1. `SELECT … FOR UPDATE` de la superviviente (la que ya tiene el hash), comprobando que
   `merged_into_id IS NULL` (L5). Por el paso 3, siempre lo es.
2. La perdedora pasa a `merged_into_id = superviviente`, y sus `artwork_source` se repuntan.
3. **Compresión de caminos (R-H2):** `UPDATE artwork SET merged_into_id = <superviviente> WHERE
   merged_into_id = <perdedora>`. Así una cadena nunca pasa de un salto, aunque la perdedora fuera ya
   destino de otros alias (el caso de [DA-4]: B desalojada vuelve con el hash de C).
4. Si la perdedora era `persistent`, la superviviente pasa a `persistent`: la promoción no se pierde
   por fusionarse.
5. `notify_artwork_changed` con la superviviente **y** la perdedora (y los alias repuntados), para que
   un cliente que sólo conoce el id viejo reciba su estado.

**El id antiguo no se borra** (ADR-0007 §1). Las **referencias** (`track.artwork_id`, etc.) se quedan
apuntando al alias: no se repuntan, porque sería escribir en cuatro módulos; quien las lee lo resuelve
(§1.6, §1.11).

**Filas fusionadas** (`merged_into_id IS NOT NULL`):
- conservan el `state` que tenían al fusionarse y no vuelven a cambiar; su estado **no se mira nunca**:
  vale el de la superviviente (R-L3);
- **nunca** las elige ninguna reclamación (paso 1, paso 2, *fetch-through*, S-bf2), ni el desalojo de
  S12, porque sus bytes son los de la superviviente;
- quien las lee sigue el alias **un** salto (§1.6, §1.7), y la compresión garantiza que basta.

**Retraso de prueba** para el paquete del owner (§10 E3): `MELORA_ARTWORK_DEV_FETCH_DELAY_MS` (S5b).
- Sólo se lee si `Settings.is_development`.
- En producción se ignora y se registra un aviso al arrancar.
- S5b lo declara en el bloque común de `docker-compose.yml` como
  `${MELORA_ARTWORK_DEV_FETCH_DELAY_MS:-0}`; sin eso, la variable del shell del owner no llega al
  contenedor.
- No es un ajuste de configuración normal: así no hay un modo de hacer lento el servidor al que se
  llegue en producción.

### 1.6 Cadena de resolución y objeto `artwork` (S8a, S8b)

- **Cadena** (ADR-0007 §5): `track.artwork_id → album.artwork_id → artista principal.artwork_id → null`.
  - Cada eslabón se resuelve primero a su superviviente: `COALESCE(a.merged_into_id, a.id)`, con un
    `LEFT JOIN` a la fila superviviente.
  - Se toma el **primer eslabón no nulo cuyo `state`, el de la superviviente, no sea
    `permanently_unavailable`** (R-L3).
  - `inherited` dice de qué eslabón salió.
- **El objeto lleva el id de la superviviente.** El cliente no ve los alias en las respuestas; sólo los
  ve en `artwork.changed` cuando acaba de haber un colapso (§1.5, paso 5).
- La cadena se resuelve **en la misma consulta** que ya lee las filas. Nunca con una consulta por fila
  (T5 lo comprueba).
- **`last_accessed_at`** se escribe **en lote después de responder**, y sólo si tiene más de un día.
  El TTL de 7 días no necesita más precisión, y una escritura por fila en cada lista sería el coste
  dominante.
- **El cuerpo depende del solicitante (R-M6):** `track_object_body` recibe el **firmante** (usuario y
  sesión) como parámetro explícito. Ningún sitio puede reutilizar un cuerpo entre sesiones, ni
  guardarlo en una caché compartida. A1 enmienda ADR-0011 §8.

### 1.7 Ruta de bytes `GET /api/v1/media/artwork/{artwork_id}/{profile}` (S7a, S7b)

**Autorización y respuesta (S7a):**
- **Orden de comprobación:** `profile` en el conjunto cerrado y `artwork_id` UUID, **antes** que el
  ticket y sin tocar disco; si no, `404` (Aud-C8).
- **Credencial:** `?ticket=` (§1.8) o `Authorization: Bearer`. Con ticket, la sesión del ticket se
  comprueba viva **en cada petición** con `session_liveness` (Aud-C7), sin exigir `playback.use`. Sin
  caché; si algún día hace falta, de segundos y con invalidación al cerrar sesión. Así un ticket de 24 h
  no sobrevive al cierre de sesión.
- Se autoriza contra el `artwork_id` **pedido**. Después se sigue `merged_into_id` un salto y se sirven
  los bytes de la superviviente.
- **Un id desconocido se responde igual que una fila `pending`** sin bytes (`404 artwork.pending`), para
  que la ruta no sirva para saber qué ids existen (L1).
- `ETag: "<content_hash>-<perfil>"`, y `304` con `If-None-Match`.
- `Cache-Control: private, max-age=<segundos que le quedan al ticket>, immutable` (con Bearer, 86400).
  Enmienda los 604800 de ADR-0007 §9 y sigue la regla del audio (`media_audio.py:49-53`).
- **`permanently_unavailable`:** `404` con el código `artwork.unavailable`, sin `Retry-After`.
- **Hasta que llegue S7b**, `available` y `pending`/`failed` responden `404 artwork.pending` con
  `Retry-After: 5`: S7a no sirve bytes, sólo deja puesta la ruta y su autorización.
- **Límites:** **600/min por sesión** y **1200/min por usuario** (L2: el login limita los intentos, no las
  sesiones vivas). El de usuario sigue el patrón `RefreshSessionRateLimiter` de la búsqueda externa
  (`external_search.py:28-33`). El dimensionado lo da la medición T2m.
- `ticket=` se redacta en los registros, como en el audio.
- Publica `artwork_profiles` en `/api/v1/server` (§2.4).

**Bytes (S7b):**
- **`available`:** el derivado WebP del perfil se genera de forma perezosa desde el `original`:
  - en `image_cpu` ([DA-7]), con *single-flight* por `(hash, perfil)`, a un temporal del mismo sistema
    de ficheros con `O_EXCL` y con `rename` (L5);
  - **espera máxima de 2 s** a un hueco de `image_cpu` (M6); si no lo hay, `404 artwork.pending` con
    `Retry-After: 5`;
  - **nunca se amplía**: si el original es menor que el perfil, el derivado sale al tamaño del original;
  - si el volumen está por debajo de `artwork_min_free_bytes` (M3), el derivado se sirve **sin
    guardarse**;
  - el `content_hash` leído de la base de datos se valida con `^[0-9a-f]{64}$` antes de construir la
    ruta (L5).
- **`pending`/`failed`: *fetch-through* (R-M3, M6).** Sólo adelanta la descarga si la fila es
  **reclamable** (la condición y la lease del paso 2, §1.5) y si hay hueco en el cupo de portadas de
  [DA-5]. Si no lo es, `404 artwork.pending` **inmediato**, sin saltarse el calendario de reintentos.
  - Si se reclama: espera **3 s** como mucho (ADR-0007 §10) **sin conexión del pool abierta** (la
    reclamación y la publicación son dos transacciones cortas). Si llega a tiempo, sirve el derivado; si
    no, `404` con `artwork.pending` y `Retry-After: 5`, y la descarga sigue en segundo plano.

### 1.8 Ticket de artwork (S6a, S6b)

**Ticket y guarda (S6a), con Aud-C8 y R-L1:**
- `mint_artwork_ticket(user_id, session_id, artwork_id, now)` **no recibe perfil**: emite `res=artwork`,
  `rid=artwork_id`, TTL de **24 h** (ADR-0006 §9) y `prf` igual a la constante `"*"` ([DA-1]).
- `mint_audio_ticket` rechaza `profile == "*"`.
- `verify_media_ticket`:
  - la comprobación de `res` contra el recurso esperado sigue siendo **incondicional** y va primero;
  - la excepción `prf="*"` depende de `expected_resource == MediaResource.ARTWORK`, **el de la ruta**,
    nunca de `claims.resource`, de `expected_profile` ni de la consulta. Prevalece sobre la redacción
    de R-L1: después de la primera comprobación las dos coinciden, pero la de la ruta es la que no puede
    venir del token;
  - **ningún comparador compartido** trata `"*"` como comodín: la excepción vive en una sola rama.
- Una unitaria demuestra que un ticket de audio con `"*"` se rechaza, y otra que uno de carátula en la
  ruta de audio da `RESOURCE_KIND_MISMATCH`.
- `authorize_artwork_request` lee `artwork_id` y `profile` de `request.path_params` (patrón
  `media_authorization.py:76-80`) y exige sesión, **no** `playback.use`. Se registra en las tres puertas
  de §0, y AT-6 pasa de una identidad a un **conjunto** de guardas.

**Renovación (S6b):** `POST /api/v1/media/tickets` acepta `kind: "artwork"` con `artwork_ids` (de 1 a 200).

**Forma exacta en el cable** (fijada por el orquestador el 2026-10-25, tras C2b; resuelve el choque con
ADR-0011 §7.2 que vio A1):
- **Petición:** `{"items": [{"kind": "artwork", "artwork_ids": ["…", …]}]}`. Para carátulas, `items` lleva
  **exactamente un** elemento, con 1–200 ids. Mezclar en la misma petición elementos de audio y de
  carátula, o mandar dos de carátula, da `422`. El tope de 50 elementos de audio no cambia. El modelo
  es una unión discriminada por `kind` con `extra: forbid` en las dos ramas, así que la petición de
  audio de hoy sigue valiendo tal cual.
- **Respuesta:** `{"artworks": [ … ]}`, un elemento por id pedido (L1), en el orden pedido y sin
  duplicados. El cliente (C2b, `lib/data/api/artwork_tickets.dart`) ya lee esta forma. Las respuestas
  de audio (`tickets`, `unavailable`) no cambian.
- No pide `playback.use`.
- Devuelve **un elemento por cada id pedido**, con la forma de los elementos de §2.5
  (`artwork_id`, `state`, `blurhash`, `url`, `expires_at`), resolviendo el alias para el estado.
- **Un id desconocido recibe un elemento `pending`, sin BlurHash y con URL firmada**: lo mismo que una
  fila conocida que aún no tiene bytes (L1). La ruta de bytes lo trata igual (§1.7).
- Como trae estado y BlurHash, la misma llamada sirve al cliente para releer en lote al reconectar
  (R-M4, §3.6). S11b le añade la anotación de interés.

### 1.9 Espera acotada a las miniaturas (S10) — [DA-2]

En las respuestas de §2.3, antes de serializar y **fuera de cualquier transacción y sin retener una
conexión del pool**:
1. Se reúnen las filas de la respuesta cuyo `artwork` no tiene `blurhash` ni ha fallado su miniatura
   en los últimos 10 min. Se toman **las 24 primeras** en el orden de la respuesta, que son las que
   están en pantalla.
2. Se lanzan sus pasos 1, **8 a la vez por respuesta**, dentro del limitador de [DA-5]. Se espera un
   máximo de **400 ms de reloj para toda la respuesta**, no por fila.
3. Las que terminan a tiempo salen con su BlurHash **desde la memoria** (el escritor de §1.5 lo guarda
   después). Las demás salen con `blurhash: null` y **siguen en segundo plano, sin cancelarse**, dentro
   de la cola acotada de §1.5; su aviso llega por `artwork.changed` (§1.10).
4. **No se espera nada** si el limitador de hosts está frenado **o saturado**, es decir, si no hay hueco
   inmediato en el cupo de miniaturas (R-M1): pagar 400 ms para no recibir nada es peor que no esperar.
5. **Tope por sesión (M5):** como mucho **48** miniaturas en cola o en vuelo por sesión; las que pasen
   no se encolan (las calculará el paso 2).

### 1.10 Tiempo real: `artwork.changed` (S11a, S11b)

- **Canal** `melora_artwork`, con el `artwork_id` como carga útil. **Lo emite sólo**
  `media/artwork_notify.py` (S4b2), al que llaman el paso 1, el paso 2, el colapso y el paso a
  `permanently_unavailable`. **S11a es la dueña de la escucha**, no de la emisión: añade el `LISTEN` y la
  relectura, y no toca a los emisores. **No se confía en la carga**: la escucha relee las filas en lote
  cada 250 ms, resolviendo el alias (regla m19 §147).
- **Registro de interés por sesión**, en la memoria de la instancia (un proceso, §0). No hace falta
  tabla `UNLOGGED`: no hay otro proceso con quien compartirlo.
  - al construir una respuesta para una sesión, se anotan las carátulas que salen sin `blurhash` o en
    `pending`; también al responder a la renovación de §1.8 (S11b);
  - cada anotación dura 10 min, con un máximo de 2000 ids por sesión (se descartan las más antiguas).
- **Entrega:** el *hub* manda `artwork.changed` **sólo** a los streams cuya sesión tenía anotado el id,
  y lo borra del registro cuando el estado es definitivo (`available` o `unavailable`). La URL se firma
  **en cada stream**, con su usuario y su sesión.
- **Tras un reinicio de la API** el registro se pierde: lo recupera el cliente, que al (re)abrir el
  stream relee en lote sus `pending` por la renovación (§3.6, R-M4), y esa llamada vuelve a anotarlas.
- **Sin canal**, el cliente recurre al *fetch-through* (§3.6). Ninguna carátula se sondea en bucle.
- **Usuarios sin permiso de descargas** (hallado al escribir A1): el stream exige y revalida cada 30 s el
  permiso de `GET /me/downloads` (ADR-0027 §1). Un usuario al que se le retire (D-35) no abre stream y no
  recibe `artwork.changed`. **Decisión del orquestador:** se acepta como degradación. Ese usuario sigue
  viendo carátulas por la respuesta (con BlurHash cuando ya existe) y por el *fetch-through* de 3 s, igual
  que «sin canal». Separar el canal de carátulas del de descargas sería un permiso o un stream nuevo, y no
  compensa en M27. T5 lo cubre con un caso.

### 1.11 Limpieza y promoción (S12) — [DA-3]

Bucle `artwork-janitor` del *lifespan*: cada hora, en lotes de 500. Las filas **evaluadas** son siempre
las de `merged_into_id IS NULL`.

**Consulta de referencias, con el alias resuelto (R-H1).** Una referencia a `X` cuenta para
`COALESCE(X.merged_into_id, X.id)`: el alias se resuelve en el lado **referenciado**, no en la fila
evaluada. Es la misma consulta en la promoción y en el `NOT EXISTS` del desalojo. Sin esto, una
superviviente cuya única referencia apunta a su alias no se promocionaría y se desalojaría.

1. **Promoción.** Pasan a `persistent` las filas `temporary_ttl` que tengan alguna referencia, **estén
   caducadas o no** (análisis §3.4):
   - `track_like`, `playlist_item`, `listen` y `track_asset` promocionan **todos** los eslabones no
     nulos de la cadena de la pista (pista, álbum y artista principal), cada uno resuelto a su
     superviviente;
   - `saved_album` promociona `album.artwork_id`;
   - `followed_artist` promociona `artist.artwork_id`;
   - `saved_external_album` y `followed_external_artist` promocionan su propio `artwork_id`.

   La promoción va en un solo sentido: una carátula nunca vuelve a temporal.

   **`display_snapshot.artwork_id` no cuenta como referencia.** Un ítem que se descarga llega a
   `track_asset` y se promociona por ahí. Uno que no se descarga se queda temporal a propósito, y si
   se desaloja vuelve con su BlurHash.
2. **Desalojo.** Para cada fila `temporary_ttl` con `last_accessed_at + artwork_ttl < now()` (R-L2), o
   por LRU si se supera el presupuesto (ADR-0007 §8.4):
   1. `SELECT … FOR UPDATE` de la fila;
   2. **la referencia se vuelve a comprobar en la misma sentencia** (`… AND NOT EXISTS (…)`, con la
      consulta de referencias de arriba);
   3. se ponen `state='pending'`, `content_hash=NULL`, `evicted_at=now()` y `fetch_attempts=0`;
   4. `COMMIT`;
   5. **sólo entonces** se borran el `original` y los derivados.

   La fila, sus fuentes y su `blurhash` se quedan **siempre** (D-246.2).
3. **Caducidad:** `artwork_ttl = 7 días` (D-59), contados desde `last_accessed_at`. Si alguien vuelve a
   ver la carátula, el BlurHash sale al instante de la base de datos y el paso 2 vuelve a bajar sólo la
   portada.
4. **Desalojo en el momento (M3):** S12 expone el desalojo LRU de **un lote** para que el paso 2 lo
   llame antes de negarse por presupuesto (§1.5).

### 1.12 Catálogo existente y materialización (S-bf1, S-bf2)

Las entidades que ya están en el catálogo (las 13 pistas reales, con sus álbumes y artistas) no tienen
URL de origen. Hacen falta dos cosas:
- **Que la materialización copie el `ImageRef` (S-bf1)** al crear o actualizar `track`, `album` o
  `artist`, con el `upsert_sources` de S4b2. Primer punto del informe: qué identificador del proveedor
  guarda cada tabla.
- **Una resolución perezosa (S-bf2)** para las que tienen `artwork_id NULL`:
  - al servirlas se encolan en memoria, sin duplicados y con tope (500, se descarta la más antigua);
  - un bucle del *lifespan* llama a `get_album`, `get_artist` o `get_song_details` a **1 llamada cada
    2 s**;
  - son llamadas a la **API** de YouTube Music, así que respetan su `RateLimited` y paran 10 min si
    salta.

---

## 2. Formas exactas

### 2.1 El objeto `artwork` — [DA-1]

```json
"artwork": {
  "artwork_id": "8a3c…-uuid",
  "state": "available",
  "blurhash": "LEHV6nWB2yk8pyo0adR*.7kCMdnj",
  "inherited": "album",
  "url": "/api/v1/media/artwork/8a3c…/{profile}?ticket=…",
  "expires_at": "2026-10-26T10:00:00Z"
}
```

| Campo | Tipo | Regla |
|---|---|---|
| `artwork_id` | uuid | Siempre presente; el de la **superviviente** (§1.6). Junto con el perfil, es la clave de la caché del cliente |
| `state` | `available` \| `pending` \| `unavailable` | Vocabulario de la red (§2.2). Un valor desconocido se trata como `pending` |
| `blurhash` | cadena o `null` | `null` hasta que exista; su llegada se anuncia con `artwork.changed` |
| `inherited` | `none` \| `album` \| `artist` | Eslabón de la cadena del que salió. Es de la **referencia**, no de la carátula |
| `url` | cadena o `null` | Plantilla con el literal `{profile}`. Presente si `state ∈ {available, pending}`, **salvo un id virtual (`m27-backfill-live.md` §2.2) que no esté `available`, que lleva `url: null` y `expires_at: null`**; `null` si `unavailable`. Con `pending` y `url: null` el cliente pinta iniciales y no pide nada |
| `expires_at` | ISO-8601 o `null` | Caducidad del ticket de `url` |

Si la cadena no da nada, se manda `"artwork": null`, como hoy, y el cliente pinta iniciales.

**Por qué esta forma:**
- **`artwork_id` y no `id`.** Es el nombre de ADR-0011 §7 y sigue la costumbre de su §8 (`album_id`,
  `artist_id`). Además evita confundirlo con el `id` de la pista o el álbum que lo contiene.
- **Un ticket por fila, con `{profile}` en plantilla, y no uno por perfil.** Los perfiles son versiones
  de **la misma** imagen: quien puede ver una puede ver todas. Firmar cinco tickets por fila
  multiplicaría por cinco el peso de las listas (ADR-0011, línea 603). Como la firma actual cubre `prf`
  (§0), la carátula usa `prf="*"`, y sólo en la ruta de artwork (§1.8).
- **Se firma también en `pending`.** Es lo que permite el respaldo del *fetch-through* de 3 s cuando el
  canal está caído (propuesta §2.4). Corrige una línea del análisis §3.5 («sólo si hay bytes
  servibles»). Cuesta un HMAC por fila, que es barato.
- **Sin `profiles` por fila:** se publican una vez en `/api/v1/server` (§2.4), como pedía ADR-0007 §9.
- **Sin `kind`:** el cliente ya sabe si dibuja un artista (círculo) o un álbum.
- **Sin `width`/`height`**, aunque estaban en ADR-0011 §7: el cliente dibuja en su caja con
  `BoxFit.cover` y elige el perfil por su tamaño, no por el del original.
- **Sin nada que afine el canal lateral de L3** (`fetched_at`, `persistence`, `last_accessed_at`).
- **Compatibilidad:** los parsers instalados dan `null` con un objeto (§0), y ninguno elige tipo por la
  presencia de `artwork`. El objeto no contiene `track`, `video_id` ni `browse_id`.

### 2.2 Del estado interno al de la red

Siempre el de la **superviviente** si la fila es un alias.

| Interno (`artwork.state`) | Red |
|---|---|
| `available` | `available` |
| `pending` (también una fila desalojada) | `pending` |
| `failed` (con reintentos pendientes) | `pending` |
| `missing` | `pending` |
| `permanently_unavailable` | `unavailable`. Casi nunca llega: la cadena salta al siguiente eslabón |
| (id desconocido, sólo en renovación y ruta de bytes) | `pending` (L1) |

### 2.3 Dónde va el objeto y quién espera

| Payload | Pieza | ¿Espera acotada ([DA-2])? |
|---|---|---|
| `track` y `track.album` (`track_row.py:504/537`): catálogo, biblioteca, playlists, historial y búsqueda local | S8a | Sí |
| Resúmenes y detalle de álbum y artista (`catalog.py`), búsqueda local, biblioteca y `recently_played` | S8b | Sí |
| Búsqueda externa y páginas externas (cabecera, filas, álbumes, singles y relacionados) | S9a | Sí |
| Biblioteca externa (`external_library.py`) | S9b | Sí |
| `display_snapshot` de descargas: se guarda `artwork_id` en el jsonb; la fila de `/me/downloads` y de `downloads.*` lleva el objeto resuelto **en la fila**, y **el `artwork_id` del jsonb no se reenvía** (`download_rows.py:227` copia el snapshot tal cual: S9c lo filtra, R-L5). Se sigue mandando `thumbnail: null` | S9c | **No** |
| Resumen de playlist | — | Sigue en `null` hasta los mosaicos ([DA-6]) |
| `downloads.snapshot`/`changed` y `artwork.changed` | — | **Nunca** |

**`downloads.changed` no puede ver cambios donde no los hay.** El ticket lleva un *nonce*, así que cada
lectura firma una URL distinta. El *hub* calcula el delta **sin** `artwork.url` ni `artwork.expires_at`
(S9c); si no, cada lectura parecería un cambio en todas las filas. El cliente hace lo mismo en
`hasSameContentAs` (C1b, R-M5).

### 2.4 Perfiles en `GET /api/v1/server`

```json
"artwork_profiles": [
  {"name": "p1", "max_px": 192}, {"name": "p2", "max_px": 320}, {"name": "p3", "max_px": 480},
  {"name": "p4", "max_px": 720}, {"name": "p5", "max_px": 1200}
]
```

Es la escalera de D-247.2. Los nombres son opacos: el cliente nunca codifica cifras (ADR-0007 §9). Lo
publica S7a.

### 2.5 Evento `artwork.changed`

```json
{"data": {"items": [
  {"artwork_id": "…", "state": "available", "blurhash": "…", "url": "…{profile}?ticket=…",
   "expires_at": "…"}
]}}
```

- **50 elementos por evento como mucho.** Cada uno ocupa ~450 B. Un evento lleno pesa ~22 KB, muy por
  debajo del tope de 64 KiB del cliente (`sse_parser.dart:23`). Si hay más, se mandan varios eventos.
- Los elementos tienen **la misma forma** que el objeto de §2.1, **sin `inherited`**, que es de la
  referencia y no de la carátula. Es también la forma de los elementos de la renovación (§1.8).
- Tras un colapso puede llegar el id de un **alias** con el estado y la URL de su superviviente
  (§1.5, paso 5); la URL firma el id del alias y la ruta resuelve el salto.

### 2.6 Errores de la ruta de bytes

- `404 artwork.pending` + `Retry-After: 5` (también: id desconocido, fila no reclamable, `image_cpu`
  sin hueco en 2 s).
- `404 artwork.unavailable`.
- `401`: ticket o sesión inválidos, o sesión cerrada. Los motivos de `ticket.py:69-75` no llegan al cuerpo.
- `429`: límite por sesión o por usuario, con `Retry-After`.

---

## 3. Cliente: qué construir

### 3.1 Modelo, parsers y cableado (C1a, C1h, C1b, CW1-CW3, C9) — R-H3

**Principio:** ninguna pieza rompe la compilación de los 27 ficheros del modelo de la maqueta. Lo nuevo
se **añade** al lado; las pantallas se cablean por áreas; lo viejo se retira al final.

- **C1a, aditiva:** un valor nuevo `ServerArtwork{artworkId, state, blurhash, urlTemplate, expiresAt}`
  en `lib/domain/server_artwork.dart`, con un único `ServerArtwork.tryParse(Object?)`: una cadena o un
  objeto sin `artwork_id` dan `null`, y un `state` desconocido da `pending`. **No toca** el `Artwork` de
  la maqueta ni a quien lo usa. `inherited` se parsea pero no se guarda en el valor (va con la fila).
- **C1h:** perfiles del *handshake*. Si no hay perfiles (servidor antiguo), no se piden imágenes y
  quedan el BlurHash o las iniciales. Comprueba que el parser del *handshake* es tolerante (§0).
- **C1b:** los parsers de respuesta pasan a producir `ServerArtwork?` en sus modelos de respuesta:
  - `catalog_responses.dart` (130/243/348/713);
  - `library_saves_repository.dart` (144/452);
  - las filas externas de `search_responses.dart` y `external_page_repository.dart`;
  - `downloads_responses.dart:409`, que pasa a leer `artwork`; y `hasSameContentAs`
    (`:591-603`) compara `artwork_id`, `state` y `blurhash` y **excluye** `url` y `expires_at` (R-M5).
- **Del objeto de la respuesta al dominio:** el dominio **ya** lleva `String artworkId`
  (`domain/track.dart:253/274`) y se queda así; **no** se pasa el objeto por `Track`, `Album`, la cola
  ni el reproductor. El recorrido es:
  1. el repositorio que parsea la respuesta **fusiona** cada `ServerArtwork` en el `ArtworkStore`
     (C2a), que recibe inyectado;
  2. pone su `artworkId` en el campo del dominio (o deja el actual si la respuesta trae `null`);
  3. `ArtworkImage` lee el almacén por `artworkId` (C5). Un id que el almacén no conoce pinta lo de
     hoy (degradado e iniciales), que es lo que hace compatible el cableado por partes.
- **Cableado por áreas (CW1-CW3)**, cada una con sus repositorios y sus pantallas, y cada una sustituye
  en su área las construcciones `Artwork(id: …)` y los `artworkFor` de la maqueta por el constructor
  nuevo de `ArtworkImage` (C5):
  - **CW1:** Home, catálogo (álbum y artista) y búsqueda, local y externa, con las páginas externas;
  - **CW2:** biblioteca (guardados, seguidos, playlists y sus filas), historial, `recently_played` y
    Downloads;
  - **CW3:** reproductor, miniplayer, barra de reproducción y cola.
- **C9, retirada:** borra lo que haya quedado sin uso del modelo de la maqueta (`Artwork`, `artworkFor`,
  el catálogo de imágenes de la maqueta). Es pequeña porque CW1-CW3 ya cambiaron los sitios de llamada;
  si al empezar encuentra más de 10 ficheros por tocar, lo dice en el informe y para.

### 3.2 Almacén de carátulas (C2a) y renovación (C2b)

- **C2a:** `ArtworkStore`, indexado por `artwork_id`.
  - Al fusionar no se retrocede: `available` gana a `pending`, y un `blurhash` no se borra con un `null`.
  - `inherited` **no** se guarda en el almacén: va con la fila que contiene la referencia.
  - Expone `pendingIds(limit)` por uso reciente, para la relectura al reconectar (§3.6).
- **C2b:** los tickets que caducan en menos de 1 h se renuevan en lote al usarlos, con
  `POST /media/tickets` (`kind: "artwork"`, hasta 200 ids). La respuesta trae la forma de §2.5 y se
  fusiona en el almacén.

### 3.3 Caché de imagen (C3)

- `ImageProvider` propio cuya clave es `(artwork_id, perfil)`, **nunca la URL** (D-245). Así un ticket
  nuevo no vuelve a descargar la imagen ni a encender el brillo.
- Es el que hace la petición de bytes, así que lleva el `Retry-After` del `404 pending` y del `429`
  (C7 lo usa).
- La caché en disco y su tope los fija A2b.

### 3.4 BlurHash (C4)

Se decodifica a 32 × 32 y se guarda en memoria por la cadena. La dependencia la decide A2b.

### 3.5 `ArtworkImage` (C5) y elección de perfil

- **Constructor nuevo**, `ArtworkImage.server(artworkId, fallbackLabel, …)`: lee el almacén por id y usa
  `fallbackLabel` para las iniciales (D-41). **El constructor actual sigue funcionando** hasta C9.
- **Qué se pinta en cada estado:**

  | Estado | Se pinta |
  |---|---|
  | id que el almacén no conoce, `artwork` nulo, o sin BlurHash | Iniciales (D-41) |
  | `pending` con BlurHash | BlurHash |
  | Portada lista | Portada con un fundido de 200 ms sobre el BlurHash |
  | `unavailable` | BlurHash quieto si lo hay; si no, iniciales (D-246.3) |

- **Sin fundido:** si la imagen llega de forma síncrona (`wasSynchronouslyLoaded`), o con movimiento
  reducido (`disableAnimations` **o** `reduceMotion`), la portada sale en seco.
- **Perfil:** el menor con `max_px ≥ lado lógico mayor × devicePixelRatio`, o el mayor si ninguno llega.
  Se calcula dentro de `ArtworkImage` con las restricciones de su caja. Esto vale para **el perfil**:
  los datos llegan por el cableado de §3.1.
- Se conservan las etiquetas semánticas que hay hoy.

### 3.6 Brillo (C6) y llegada de la portada (C7)

**El brillo (C6)** es diseño propio, con los parámetros de la investigación §6.3-§6.5:
- **Reloj:** un único controlador por lista, en un ancestro `ShimmerScope`.
- **Cuándo aparece:** a los **300 ms**, si la portada no ha llegado. Con movimiento reducido no
  aparece.
- **Movimiento:** una pasada lineal de **1200 ms** y una pausa de **400 ms**. Se invierte en RTL.
- **Banda:** del **25-30 %** del ancho, inclinada **20°**. Blanca, con alfa de 0,2-0,3 en
  `BlendMode.plus`; oscura y suave si el color medio del BlurHash tiene una luminancia mayor que 0,7.
- **Cuándo se apaga:** al llegar la portada, con el `404` del *fetch-through* o **a los 5 s** como mucho.
- **Rendimiento y accesibilidad:** cada carátula va en un `RepaintBoundary` y con `ExcludeSemantics`.
- **Sin tiempo mínimo visible:** opción (a) de la investigación §6.3, **confirmada por el owner (O2)**.
  La portada aparece en cuanto llega, aunque corte la línea a mitad de pasada.

**La llegada de la portada (C7):**
- `artwork.changed` actualiza el almacén.
- **Sin canal conectado**, una carátula `pending` pide su URL en el momento (*fetch-through*) y respeta
  `Retry-After`, con 3 intentos como mucho por carátula y sesión de la app.
- **Con el canal conectado**, se espera al evento y sólo se hace **una** petición de respaldo, a los 5 s.
- **Al (re)abrir el stream (R-M4):** el cliente relee en lote, por la renovación de C2b, las `pending`
  del almacén (`pendingIds(200)`), una vez por reconexión. Cubre lo que pasó a definitivo mientras el
  canal estaba caído o la API se reiniciaba (§1.10).
- El brillo no se vuelve a encender en los reintentos.
- **Ante un `429` de la ruta de bytes**, se espera lo que diga `Retry-After` (10 s si no lo dice) sin
  volver a encender el brillo. Las peticiones salen en serie por carátula, y como mucho 6 a la vez.

### 3.7 Tope del reproductor en tableta (C8)

En `player_screen.dart:161`, el lado pasa a ser
`min(min(ancho, alto), max(400, 1200 / devicePixelRatio))` (D-247.3).

---

## 4. Decisiones del arquitecto y enmiendas a los ADR

**[DA-1] Una sola forma JSON.**
- Es la de §2.1. Prevalece sobre ADR-0007 §9 y sobre ADR-0011 §7, y A1 enmienda los dos.
- El ticket lleva `prf="*"`, sólo cuando el recurso esperado por la ruta es artwork (§1.8, Aud-C8).
- Los motivos están en §2.1.

**[DA-2] Excepción escrita a ADR-0007 §10** (D-246.1, opción c).
- **Qué se espera:** sólo la **miniatura**, y sólo en las filas sin BlurHash.
- **Cuánto:** **400 ms de reloj por respuesta**, con **8 a la vez** y **24 filas** como mucho, y **nada**
  si el cupo de miniaturas no tiene hueco inmediato. Lo que no llega se manda por evento, sin cancelarse.
- **Por qué 400 ms:**
  - una miniatura en frío tiene un p90 de 118-160 ms, así que con 8 a la vez y la conexión reutilizada
    caben 24 en 2-3 idas y vueltas;
  - es una décima parte del presupuesto de clic de 5 s de ADR-0020 §6.1;
  - no llega al segundo a partir del cual Fluent pide un indicador.
- La portada buena **nunca** se espera en **las rutas de listas** (R-L4). La única espera de la portada
  es la de 3 s del *fetch-through*, en la ruta de bytes (§1.7).

**[DA-3] La promoción va en la pasada de limpieza, no en la escritura.** Se confirma la opción (b) del
análisis §3.4.
- **Lo que se garantiza:** una carátula que tiene referencia —directa o **a través de un alias**
  (R-H1)— **cuando se evalúa la sentencia de desalojo** no pierde nunca su fichero. La comprobación va
  en la misma sentencia que la marca, y el fichero se borra **después** del `COMMIT`.
- **Lo que queda abierto:** una referencia que se crea en una transacción concurrente que aún no ha
  confirmado. En ese caso sólo se pierde el **fichero**; la fila, el BlurHash y la fuente se quedan, y
  el paso 2 vuelve a bajar la portada. Es el coste que D-246.2 acepta.
- **Desfase con el backup (D-79):** una hora como mucho, porque la promoción revisa todas las temporales
  con referencia, no sólo las caducadas.
- **Por qué no en la escritura:** habría que tocar seis caminos de escritura en cuatro módulos, algunos
  en el worker con permisos restringidos (0038). La pasada vive sólo en Media.
- **Esto no vale para los mosaicos.** ADR-0007 §7 y §8.6 exigen que las componentes de un mosaico sean
  `persistent` **en la misma transacción** que publica su clave. Esa regla **no** se relaja y llegará
  con los mosaicos; A1 lo deja escrito para que nadie le aplique [DA-3].
- La consulta corre en la API, que ya lee las tablas privadas. Sólo devuelve ids de `artwork`, nada de
  usuarios.

**[DA-4] Tras caducar, vuelve a `pending`; no hay estado `evicted` nuevo.** La fila queda con
`content_hash=NULL` y con `evicted_at` puesto.
- Ningún camino necesita distinguir «nunca bajada» de «bajada y desalojada». Saltarse la miniatura ya se
  deduce de `blurhash IS NOT NULL`, y a la operación le basta `evicted_at`.
- Un valor nuevo obligaría a tocar `_PINNED`, el mapeo de §2.2 y el vocabulario de la red, para acabar
  mostrando lo mismo.
- No se reutiliza `missing`: es la anomalía de la reconciliación (§8.5) y tiene que seguir
  significando eso.
- **Matiz a la invariante de ADR-0007 §1**, que escribe A1: «una fila **con** bytes no cambia de bytes;
  una `temporary_ttl` desalojada puede volver con otro `content_hash` si el proveedor recodificó la
  imagen, y si ese hash ya existe se fusiona con compresión de caminos (§1.5); una `persistent`, nunca».
  - Es seguro porque una temporal no puede componer mosaicos ([DA-3]).
  - En el cliente, la caché por `(artwork_id, perfil)` puede seguir mostrando los bytes anteriores,
    que son la misma portada.
- **Crecimiento de las tablas (R-L7, M5):** las filas `artwork` y `artwork_source` no se borran nunca
  (D-246.2). Lo acota la búsqueda externa, **60 por usuario y minuto** (`external_search.py:71`): con
  ~50 imágenes por búsqueda, el techo teórico es ~3000 filas por usuario y minuto, y cada par de filas
  ocupa ~1 KB con índices, o sea ~1 GB por millón. El uso real de una instancia de pocos usuarios está
  en decenas de miles de filas al año. D1 lo deja en el README.

**[DA-5] Los hosts de imagen tienen su propio ritmo, separado del freno de 429.**
- **Por qué separado:** `yt3`/`lh3.googleusercontent.com` son otros orígenes, no la API de YouTube Music,
  y se midieron cero 429 en ~150 peticiones.
- **`ImageHostLimiter`, de la instancia** (un proceso, `api_entrypoint.py:124`; §0):
  - 12 peticiones simultáneas, 8 de ellas reservadas para miniaturas y 4 para portadas (el paso 2 y el
    *fetch-through* comparten las 4);
  - 20 peticiones por segundo como mucho;
  - con un 429, un 403 o un 5xx frena 30 s, y el freno se duplica en cada repetición hasta 10 min;
  - expone «hay hueco ahora» además de «esperar hueco» (§1.9).
- **Nunca** alimenta `scheduler_health` ni frena las descargas, y el freno de descargas tampoco frena las
  imágenes.
- Enmienda ADR-0007 §3.6: el «*pacing* por proveedor» se aplica **por host de imagen**.
- Sólo la resolución perezosa de S-bf2 llama a la API de YouTube Music, y ésa sí respeta `RateLimited`.

**[DA-6] Los mosaicos quedan fuera de M27.**
- Las playlists siguen con `artwork: null` y las iniciales.
- El siguiente número libre es **M28**, porque el más alto usado es M27 (`open-questions.md:4176`). Se
  propone para «Mosaicos de playlists y mixes»: ADR-0007 §6/§6.1, perfiles P1-P4 (D-247.5) y promoción
  de las componentes en la misma transacción.
- El owner confirma el número y el orden (pregunta O1, **pendiente**).

**[DA-7] Las imágenes se decodifican en el proceso de la API, en hilos acotados; riesgo aceptado (M4).**
- **Decisión:** un único ejecutor `image_cpu` de **4 hilos** (`asyncio.to_thread` con semáforo) para
  toda operación de Pillow: miniatura (S4b2), portada y hash (S5a) y derivados (S7b, que dentro usa como
  mucho 2). Fuera del bucle de eventos; Pillow suelta el GIL al decodificar.
- **Por qué no un `ProcessPool` ni el worker:**
  - la amenaza es que un fallo de memoria del decodificador llegue a las credenciales de la base de
    datos y a la clave HMAC. Un `ProcessPool` con `fork` copia la memoria del padre, **clave incluida**:
    aísla caídas, no la revelación;
  - sólo aislaría de verdad un contexto `spawn`, con la función en un módulo hoja que no importe
    ajustes ni motor, el entorno limpio (las credenciales llegan por variables de entorno a todo el
    contenedor) y un `RLIMIT_AS` que sólo existe en Linux. Es un subsistema nuevo para un riesgo que
    hoy es bajo;
  - el worker tiene sus propias credenciales y no es menos sensible; además la ingesta vive en el
    *lifespan* de la API ([DA-3], §0).
- **Riesgo aceptado, dicho tal cual:** un RCE en libwebp/libjpeg/libpng a través de una imagen
  manipulada **alcanzaría la clave HMAC de los tickets y las credenciales de `melora_app`**.
- **Lo que lo hace improbable, y que son condiciones de las piezas:**
  - la URL sale sólo del proveedor y de cuatro hosts de la CDN de Google, que recodifica (S3);
  - `formats=["JPEG","PNG","WEBP"]`, cabecera comprobada antes de decodificar, tope de píxeles y
    nada animado (S4a);
  - A2a fija una versión reciente de Pillow; D1 escribe en el README que la imagen de `api` se
    reconstruye con cada parche de seguridad de libwebp/libjpeg/libpng o de Pillow.
- **Cuándo se revisa (cualquiera de las tres):** un host fuera de la CDN de Google en la lista
  permitida; la portada subida de playlist (D-10), que trae imágenes del usuario; o un CVE en un
  decodificador en uso sin parche disponible. Entonces se pasa a un proceso `spawn` aislado como el
  descrito.
- Lo escribe A1 en ADR-0007 §3; **no** es de A2a, que sólo elige dependencias.

**Enmiendas que escribe A1:**

| ADR | § | Enmienda |
|---|---|---|
| 0007 | §1 | `blurhash`, `blurhash_computed_at`, `evicted_at`, `merged_into_id` con compresión de caminos y lease; `content_hash` nullable con índice único parcial y `CHECK` hexadecimal; sin `local_storage_reference` ni `expires_at`; matiz de la invariante ([DA-4]); crecimiento de las tablas |
| 0007 | §2 | Perfil de ingesta de 1280 y escalera 192/320/480/720/1200 (D-247); normalizador v1 con un solo parser |
| 0007 | §3 | Ingesta en dos pasos; topes de la miniatura (64 KiB, 128 px) y sobre bytes decodificados; DNS por `is_global`; `ImageHostLimiter` ([DA-5]); decodificación en hilos y riesgo aceptado ([DA-7]) |
| 0007 | §7 | Temporal salvo referencia privada (D-246.2), con el alias resuelto; promoción en la pasada ([DA-3]), salvo los mosaicos |
| 0007 | §8.1 | La fila y el BlurHash no se borran nunca; tras desalojar, `pending` ([DA-4]); presupuesto comprobado antes de publicar (M3) |
| 0007 | §9 | Forma de §2.1; `max-age` igual a lo que le queda al ticket; el cliente guarda en caché por `(artwork_id, perfil)` |
| 0007 | §10 | Excepción de [DA-2]; BlurHash quieto en vez de iniciales (D-246.3) |
| 0011 | §7 | Forma de §2.1 (sin `width`/`height`); `POST /media/tickets` con `kind: "artwork"` y su respuesta para ids desconocidos; `artwork_profiles` en `/api/v1/server` |
| 0011 | §8 | **El cuerpo `track` depende del solicitante** (lleva un ticket por sesión): el firmante es parámetro explícito y el cuerpo no se reutiliza entre sesiones (R-M6) |
| 0009 / 0027 | catálogo / canal | `artwork.changed`, canal `melora_artwork` con un único emisor, entrega según el registro de sesión y relectura del cliente al reconectar; un proceso de API (si cambia, revisar) |
| 0006 | §9 | `prf="*"` sólo cuando el recurso esperado por la ruta es artwork; `mint_artwork_ticket` sin perfil |
| guía de UI | R7/R11 | Excepción de D-246.4: con movimiento reducido, en las carátulas «cargando» y «falló» se ven igual |

---

## 5. Pruebas

**Unitarias, dentro de cada pieza** (`tests/unit` y `tests/architecture` juntas):
- **S1a/S1b:** respuestas grabadas con `thumbnails`; el normalizador rechaza IP literales y `userinfo`.
- **S3:** IPs prohibidas en v4 y v6, con `::ffff:127.0.0.1`, `64:ff9b::a9fe:a9fe` y `2002:7f00:1::`; un
  host con una dirección buena y otra mala se rechaza; *rebinding*; cuatro redirecciones; corte de
  bytes; **bomba gzip** y `Content-Encoding` distinto de `identity`; `Content-Length` excesivo; host
  fuera de la lista; **un SNI o un certificado erróneos fallan** (L4).
- **S4a:** bomba de descompresión (un PNG de 10 000 × 10 000 comprimido), `Content-Type` falso, GIF
  animado, un formato fuera de los tres, dimensiones excesivas y BlurHash estable; la extensión sale
  del formato detectado.
- **S4b1:** cupos reservados, 20 rps, freno exponencial y «hueco ahora».
- **S4b2:** **concurrencia del `upsert`**: dos llamadas simultáneas con la misma URL nueva dejan una
  fila `artwork` y una fuente (R-M2); una entrada con la URL repetida no falla; el escritor guarda en
  un `UPDATE` por lote; la cola descarta la más antigua al llenarse.
- **S5a:** una fila fusionada no se reclama; el presupuesto se comprueba antes de publicar; barrido de
  temporales huérfanos.
- **S5b:** compresión de caminos; la superviviente hereda `persistent`; el retraso de prueba se ignora
  fuera de desarrollo.
- **S6a:** un ticket de audio con `prf="*"` se rechaza; `mint_audio_ticket` rechaza `"*"`; uno de
  carátula en la ruta de audio da `RESOURCE_KIND_MISMATCH`; AT-6 con un conjunto.
- **S7a:** perfil e id inválidos dan `404` sin leer el ticket; sesión cerrada con ticket vivo da `401`.
- **S12:** la consulta de referencias con cada tabla, la cadena heredada (un like a una pista sin
  portada propia promociona la del álbum) y **una referencia a un alias** promociona a la superviviente.
- **C1b:** `hasSameContentAs` cambia con `state`/`blurhash` y no con `url`/`expires_at`.

**Integración** (`test-verifier`, contra `melora_ci` y con un **servidor de imágenes falso** en local,
inyectado en el constructor del cliente anti-SSRF):

| Pieza | Qué prueba | Rojo que hay que ver |
|---|---|---|
| T1 | Pasos 1 y 2: BlurHash guardado, fichero publicado, colapso por hash con alias, **colapso de una fila que ya era destino de otro alias** (R-H2), reintentos y `permanently_unavailable` | Mutación: quitar la compresión de caminos (A queda a dos saltos y recibe `pending` para siempre) |
| T2 | Ticket y ruta: `401` (también tras cerrar sesión, Aud-C7), `304`, `404 pending` con `Retry-After`, id desconocido igual que `pending`, *fetch-through* dentro de 3 s y sólo si la fila es reclamable, límite por sesión y por usuario; **renovación** `POST /media/tickets` con `kind: "artwork"`, ids desconocidos con la misma forma | Mutación: aceptar `prf="*"` en audio |
| T2m | **Medición, no prueba:** cuántas peticiones de bytes hace Home → búsqueda → álbum en frío, y si 600/min por sesión aguanta. Informe con las cifras | — (no hay rojo; es una medida) |
| T3a | Espera acotada: con el servidor falso lento y **varias respuestas a la vez**, cada una sale en ≤ 400 ms + ε, sin agotar el pool, y el BlurHash aparece después; con el cupo saturado no se espera | Mutación: esperar sin tope |
| T3b | `artwork.changed` llega sólo a la sesión interesada; dos usuarios; URL firmada con la sesión del stream; la renovación anota interés | Mutación: enviarlo a todos |
| T4 | Una temporal caduca y se desaloja conservando la fila y el BlurHash; una con referencia (también heredada **y a través de un alias**) se promociona y no se borra; **vuelta tras desalojo** `pending` → `available`, también con un hash que ya es de otra fila | Mutación: comparar las referencias sin resolver el alias |
| T5 | La cadena en las consultas reales de S8a/S8b/S9a: herencia pista → álbum → artista, salto de `permanently_unavailable`, alias resuelto y **sin N+1** (número de consultas constante con 1 y con 50 filas) | Mutación: no saltar `permanently_unavailable` |
| T6 | El delta del *hub* de descargas: dos lecturas seguidas sin cambios no producen `downloads.changed`; un cambio de BlurHash sí; el `artwork_id` del jsonb no sale | Mutación: incluir `url` en el delta |
| T7 | S-bf: la materialización copia el `ImageRef`; la resolución perezosa rellena `artwork_id` de una entidad existente y para 10 min con `RateLimited` | Mutación: no parar con `RateLimited` |
| C-IT | Widget: iniciales → BlurHash → brillo a los 300 ms → portada con fundido; apagado a los 5 s; movimiento reducido; un ticket nuevo no vuelve a pedir la imagen; **al reabrir el stream se relee el lote de `pending`** (R-M4) | Mutación: clave de caché por URL |

En todas: **tu prueba no vale si no la has visto ponerse roja; pega la salida**. **Se revierte la
mutación antes de informar**, y si te quedas sin turnos, dilo en la primera línea.

---

## 6. Seguridad

- **SSRF (S3):** lista permitida de hosts; DNS por `is_global` con las direcciones embebidas
  desenvueltas y todas comprobadas; conexión fijada a la IP comprobada con `verify` activo y SNI y
  `Host` correctos; redirecciones comprobadas; sin proxies del entorno; `Accept-Encoding: identity` y
  topes sobre bytes decodificados; la URL sale sólo del proveedor. La lista inyectable existe sólo en el
  constructor, para las pruebas.
- **Imágenes no confiables (S4a, S4b2, S5a, S7b):**
  - píxeles y bytes con tope antes de decodificar; `formats=` con tres formatos, y nada animado;
  - los derivados se recodifican y el original no se sirve nunca;
  - todo Pillow en `image_cpu` ([DA-7]), con espera máxima en los derivados;
  - **riesgo aceptado** de [DA-7]: un RCE en un decodificador alcanzaría la clave HMAC y las
    credenciales de la base de datos; mitigaciones y disparadores de revisión, allí.
- **Tickets y autorización (S6a, S6b, S7a, S8a):**
  - `prf="*"` sólo cuando la ruta espera artwork, con `res` comprobado antes e incondicionalmente
    (Aud-C8); `mint_artwork_ticket` sin perfil y `mint_audio_ticket` rechaza `"*"`;
  - la carátula pide sesión viva en **cada** petición (Aud-C7), no `playback.use`;
  - la guarda está registrada en las tres puertas y en AT-6;
  - un ticket por usuario, sesión y carátula, autorizado contra el id pedido antes de seguir el alias;
  - `profile` e id validados antes de tocar el ticket y el disco;
  - límite por sesión y por usuario;
  - ids desconocidos indistinguibles de `pending`, en la renovación y en la ruta (L1); ids aleatorios
    (R-M2);
  - `ticket=` redactado en los registros; la URL de origen no llega nunca al cliente;
  - el cuerpo `track` no se reutiliza entre sesiones (R-M6).
- **Privacidad (S11b, S12):**
  - `NOTIFY` lleva sólo el `artwork_id` de una fila compartida y no decide nada;
  - el registro de interés es por sesión, así que nadie sabe qué carga otro usuario;
  - la pasada de limpieza sólo devuelve ids de `artwork`;
  - la fila `artwork` no tiene dueño, y ni `persistence` ni `last_accessed_at` salen nunca por la API.
- **Riesgo aceptado: canal lateral del estado compartido (L3, D-46/D-83).** Que una portada siga
  `available` sin accesos recientes sugiere que alguien la tiene referenciada; que tenga `blurhash` en la
  primera vista, o lo que tarda el *fetch-through*, sugiere que otro usuario la vio hace poco. Es
  inherente a un catálogo compartido y deduplicado. Lo mitiga no exponer `persistence`,
  `last_accessed_at` ni `fetched_at`, y no se añadirá ningún campo que lo afine. Los ids aleatorios
  (R-M2) evitan que se pueda preguntar por una URL sin verla.
- **Disco (S5a, S7b, S12):** temporal del mismo sistema de ficheros con nombre aleatorio y `O_EXCL`, y
  `rename`; barrido de huérfanos al arrancar; rutas derivadas del hash, validado con `^[0-9a-f]{64}$`
  también al leerlo; extensión del formato detectado; presupuesto y espacio libre mínimo comprobados
  antes de publicar (M3), con aviso cuando las persistentes se acercan al presupuesto.
- **Trabajo de fondo acotado (S4b2, S10, S-bf2):** cola global de miniaturas con descarte, tope por
  sesión y cola de la resolución perezosa con tope (M5).
- **Retraso de prueba (S5b):** sólo en desarrollo; en producción se ignora y avisa.

---

## 7. Documentación

- **A1**, antes de S2: las enmiendas de §4, incluidas ADR-0011 §8 (R-M6) y [DA-7].
- **D1**, al cierre:
  - ADR-0004 §8: las rutas del backup (`**/original.*` de las persistentes, sin los derivados) y la
    condición de D-79;
  - `MeloraServer/README.md`: los ajustes nuevos (`artwork_storage_budget`, `artwork_min_free_bytes`,
    `artwork_ttl` y límites), el crecimiento de las tablas ([DA-4]) y la regla de reconstruir la imagen
    con cada parche de los decodificadores ([DA-7]);
  - `docs/architecture/overview.md`: los tres bucles nuevos del *lifespan* y el ejecutor `image_cpu`.

---

## 8. Piezas (una por encargo)

- **Prioridad dentro de cada encargo:** **informe primero** (si se queda sin turnos, lo dice en la primera
  línea) → implementación → unitarias. La integración va siempre aparte, para `test-verifier`.
- **Las condiciones de la auditoría son criterios de aceptación** de su pieza, en la columna «Hecho
  cuando». Una pieza no se da por hecha si falta una.
- **Servidor:** una pieza a la vez.
- **Cliente:** en secuencia entre sí y **en paralelo con cualquier pieza de servidor**.
- **`test-verifier`** no se solapa con piezas de servidor, porque comparten `melora_ci`.

Columnas: **Seg** = necesita revisión de seguridad específica. **ADR** = la bloquea un ADR de dependencia.

| # | Lado | Pieza | Depende de | Ficheros | Prioridad interna | Hecho cuando | Seg | ADR |
|---|---|---|---|---|---|---|---|---|
| A1 | docs | Enmiendas de §4 a ADR-0007/0011 (§7 **y §8**)/0009/0027/0006 y a la guía de UI, con [DA-7] | esta spec | ADRs, `ui-feedback-guide.md` | 0007 → 0011 → resto | escritas y cruzadas | — | — |
| A2a | docs (Opus) | ADR de dependencias del servidor: Pillow (licencia, ruedas, `libwebp` en la imagen, **versión reciente fijada**, M4) y BlurHash (paquete o propio) | — | `docs/decisions/00xx-*.md` | Pillow → BlurHash | aceptado por el owner | — | — |
| A2b | docs (Opus) | ADR de dependencias del cliente: decodificador de BlurHash y caché en disco (propia o `cached_network_image` con `cacheKey`), comprobados en Windows y Android | — | `docs/decisions/00xx-*.md` | BlurHash → caché | aceptado por el owner | — | — |
| S1a | servidor | `ImageRef` y normalizador v1 con `httpx.URL` (sin IP literal ni `userinfo`); traductores de álbum y artista (4 tipos) | A1 | `providers/catalog.py`, `providers/youtube_music.py`, unitarias | normalizador → álbum → artista | unitarias + arquitectura verdes | — | — |
| S1b | servidor | Traductores de pista (3 tipos); **antes, medir** el host de `get_song_details` | S1a | ídem | medición → pistas → `SongDetails` | ídem | — | — |
| S2 | servidor | Migración 0039 (§1.2: sin `expires_at`, `CHECK` del hash, FK diferida de `artwork_source`), enums de dominio y `_PINNED`; **antes, comprobar** dónde corre la materialización | A1 | `migrations/versions/0039_artwork.py`, enums en `media/`, prueba de enums | tablas → FK → enums → permisos → bajada | subida/bajada/subida y **batería completa** verdes | — | — |
| S3 | servidor | Cliente HTTP anti-SSRF (§1.3); **antes, comprobar** `sni_hostname` en el `httpx` instalado | A1 | `media/image_fetch.py`, unitarias | DNS `is_global` → conexión fijada → redirecciones → topes y codificación | unitarias verdes; **M1** (identity, bytes decodificados, `Content-Length`, bomba gzip), **M2** (`is_global` con desenvoltura, todas las direcciones, sin IP literal ni `userinfo`, las tres IPs de prueba), **L4** (`verify` activo, `Host`, corchetes, SNI/certificado erróneos fallan) | **Sí** | — |
| S-ops | servidor | Dockerfile con Pillow y WebP; reconstruir `api` y `worker`; pegar `features.check('webp')` | A2a | `Dockerfile`, `pyproject.toml` | dependencia → imagen → comprobación | salida pegada; versión de Pillow la de A2a | — | **A2a** |
| S4a | servidor | Decodificador seguro, BlurHash y ejecutor `image_cpu` (§1.4, [DA-7]) | S-ops | `media/image_decode.py`, `media/image_cpu.py`, unitarias | topes → formatos → `image_cpu` → BlurHash | unitarias verdes, bomba incluida; **M4** (`formats=` con tres, todo Pillow en `image_cpu`); extensión del formato detectado (L5) | **Sí** | **A2a** |
| S4b1 | servidor | `ImageHostLimiter` ([DA-5]): cupos, 20 rps, freno exponencial, «hueco ahora» | S3 | `media/image_host_limiter.py`, unitarias | cupos → ritmo → freno | unitarias verdes | — | — |
| S4b2 | servidor | Paso 1: `upsert_sources` sin huérfanas, miniatura → BlurHash en memoria, escritor por lotes, *single-flight*, cola acotada y `artwork_notify.py` (§1.5) | S2, S4a, S4b1 | `media/artwork_store.py`, `media/artwork_ingest.py`, `media/artwork_notify.py` | `upsert` → miniatura → escritor → cola → notify | unitarias verdes, concurrencia del `upsert` incluida (R-M2); **M4** (decodificar en `image_cpu`); **M5** (cola global con descarte) | **Sí** (escritura en rutas GET) | — |
| S5a | servidor | Paso 2: bucle `artwork-fetcher`, condición `reclamable` y lease, ingesta a 1280, publicación, presupuesto, reintentos, `permanently_unavailable`; filas fusionadas fuera | S4b2 | `media/artwork_ingest.py`, `app.py` (*lifespan*) | reclamación → descarga → publicación → presupuesto → reintentos | unitarias verdes; **M3** (presupuesto y espacio libre antes de publicar, aviso de persistentes); **M4** (portada y hash en `image_cpu`); **L5** (temporal en el mismo FS con `O_EXCL`, barrido al arrancar, hash validado) | **Sí** | — |
| S5b | servidor | Colapso por hash: superviviente bloqueada, compresión de caminos, herencia de `persistent`, notify de los dos; retraso de prueba en desarrollo y en compose | S5a | `media/artwork_ingest.py`, `platform/config.py`, `docker-compose.yml` | colapso → compresión → retraso de prueba | unitarias verdes; superviviente comprobada sin alias (L5) | **Sí** | — |
| T1 | test-verifier | §5 T1 | S5b | `tests/integration/test_artwork_ingest.py` | paso 1 → paso 2 → colapso → colapso de un destino → fallos | rojo visto | — | — |
| S6a | servidor | Ticket de artwork y `authorize_artwork_request`, tres puertas, AT-6 con conjunto (§1.8) | — | `media/ticket.py`, `interfaces/http/media_authorization.py`, arquitectura | `mint`/`verify` → guarda → puertas → AT-6 | unitarias + arquitectura verdes; **Aud-C8** (`res` primero e incondicional; excepción por el recurso de la ruta; `mint_artwork_ticket` sin perfil; ningún comparador compartido con comodín; `mint_audio_ticket` rechaza `"*"`) | **Sí** | — |
| S6b | servidor | Renovación `POST /media/tickets` con `kind: "artwork"`: forma de §2.5, alias resuelto | S6a, S2 | `routes/media_tickets.py`, unitarias | validación → respuesta → desconocidos | unitarias verdes; **L1** (un elemento por id pedido; desconocido como `pending` con URL) | **Sí** | — |
| S7a | servidor | Ruta de bytes: validación, autorización, sesión viva, alias, caché HTTP, límites, `artwork_profiles` en `/api/v1/server`; sin bytes todavía (§1.7) | S5b, S6a | `routes/media_artwork.py`, `routes/server.py` | validación → autorización → alias → caché HTTP → límites → perfiles | unitarias verdes; **Aud-C7** (sesión viva en cada petición con ticket); perfil e id antes del ticket (Aud-C8); **L2** (límite por usuario); desconocido como `pending` (L1) | **Sí** | — |
| S7b | servidor | Derivados perezosos y *fetch-through* (§1.7) | S7a | `media/derivatives.py`, `routes/media_artwork.py` | derivado → espera máxima → *fetch-through* | unitarias verdes; **M6** (2 s a `image_cpu`, *fetch-through* por cupo de portadas y lease, sólo si reclamable, R-M3); **M3** (sin guardar bajo el mínimo libre); **L5** (temporal con `O_EXCL`, hash validado); informe con la proporción derivados/original | **Sí** | — |
| T2 | test-verifier | §5 T2 (sin la medición) | S7b, S6b | `tests/integration/test_artwork_route.py` | `401` → `304` → `404 pending` → renovación → límites | rojo visto | — | — |
| T2m | test-verifier | §5 T2m: medición de peticiones en frío | T2 | informe, sin prueba nueva | Home → búsqueda → álbum | cifras pegadas | — | — |
| S8a | servidor | Objeto en `track_row.py` (pista y álbum): cadena con alias en la consulta, firmante explícito, `last_accessed_at` en lote | S7a | `interfaces/http/track_row.py`, `media/artwork_refs.py` | cadena → objeto → firmante → acceso | unitarias + arquitectura verdes; cuerpo no reutilizable entre sesiones (R-M6) | **Sí** (firma por fila) | — |
| S8b | servidor | Objeto en `catalog.py`, búsqueda local, `library.py` y `recently_played` | S8a | esas rutas | catálogo → búsqueda → biblioteca | ídem | — | — |
| S9a | servidor | Externos: búsqueda y páginas, con `upsert` al traducir (fuera de la transacción de lectura) | S1b, S8b | `routes/search.py`, `routes/external_pages.py` | búsqueda → álbum → artista | ídem | — | — |
| T5 | test-verifier | §5 T5 | S9a | `tests/integration/test_artwork_chain.py` | herencia → `permanently_unavailable` → alias → N+1 | rojo visto | — | — |
| S9b | servidor | Biblioteca externa: `artwork_id` al seguir y guardar | S9a | `routes/external_library.py` | seguir → guardar → leer | ídem | — | — |
| S9c | servidor | `display_snapshot.artwork_id`, objeto en las filas de `/me/downloads` y `downloads.*` sin reenviar el jsonb, delta del *hub* sin URL | S9b | `routes/downloads.py`, `routes/bulk_downloads.py`, `download_rows.py`, *hub* | snapshot → filas → *hub* | ídem | — | — |
| T6 | test-verifier | §5 T6 | S9c | `tests/integration/test_artwork_downloads_delta.py` | sin cambios → cambio → jsonb | rojo visto | — | — |
| S-bf1 | servidor | `ImageRef` en la materialización; **antes, decir** qué identificador del proveedor guarda cada tabla | S9c | materialización | identificadores → materialización | ídem | — | — |
| S-bf2 | servidor | Resolución perezosa del catálogo existente, con cola acotada y freno. **Alcance fijado por el orquestador tras S-bf1 (2026-10-26):** pistas por `track_recording.video_id` → `get_song_details`; artistas con `artist_provider_ref` de YouTube Music → `get_artist`; `followed_external_artist` y `saved_external_album` por su `browse_id` (las filas anteriores a S9b). **Los álbumes del catálogo quedan fuera:** no guardan identificador del proveedor y la materialización no los crea (sólo la semilla de demostración); su carátula sale de la cadena de la pista | S-bf1 | `media/artwork_backfill.py`, `app.py` | cola → bucle → freno | ídem | — | — |
| T7 | test-verifier | §5 T7 | S-bf2 | `tests/integration/test_artwork_backfill.py` | materialización → resolución → freno | rojo visto | — | — |
| S10 | servidor | Espera acotada ([DA-2]) | S9c | `media/artwork_wait.py`, las rutas de §2.3 | presupuesto → sin hueco no espera → tope por sesión → sin cancelar | unitarias verdes; **M5** (tope por sesión); sin conexión del pool durante la espera (R-M1) | — | — |
| T3a | test-verifier | §5 T3a | S10 | `tests/integration/test_artwork_wait.py` | tope → concurrentes → saturado → segundo plano | rojo visto | — | — |
| S11a | servidor | Escucha de `melora_artwork` que relee en lote resolviendo el alias (no toca a los emisores) | S10 | `realtime/listener.py` | `LISTEN` → relectura | unitarias verdes | — | — |
| S11b | servidor | Registro de interés por sesión (también desde la renovación), entrega por stream, firma en el stream y lotes de 50 | S11a, S6b | `realtime/hub.py`, `media/artwork_interest.py`, `routes/media_tickets.py` | registro → entrega → lotes → renovación | unitarias verdes | **Sí** | — |
| T3b | test-verifier | §5 T3b | S11b | `tests/integration/test_artwork_events.py` | sesión → dos usuarios → firma → renovación | rojo visto | — | — |
| S12 | servidor | Bucle `artwork-janitor`: consulta de referencias con alias, promoción, desalojo con comprobación en la sentencia, presupuesto y desalojo de un lote para el paso 2 | S9c, S5b | `media/artwork_janitor.py`, `media/artwork_ingest.py`, `app.py` | referencias con alias → promoción → desalojo → presupuesto | unitarias verdes, referencia a un alias incluida (R-H1); **M3** (desalojo en el momento); nada nuevo expuesto (L3) | **Sí** (borrado correcto y privacidad) | — |
| T4 | test-verifier | §5 T4 | S12 | `tests/integration/test_artwork_janitor.py` | desalojo → promoción heredada y por alias → vuelta tras desalojo → externos | rojo visto | — | — |
| C1a | cliente | `ServerArtwork` y `tryParse`, aditivo (no toca el `Artwork` de la maqueta) | A1 | `lib/domain/server_artwork.dart` | modelo → parser | `flutter analyze` limpio y pruebas verdes | — | — |
| C1h | cliente | Perfiles del *handshake* (comprobar que es tolerante) | C1a | *handshake* | tolerancia → perfiles | ídem | — | — |
| C1b | cliente | Parsers de §3.1 a `ServerArtwork?` en los modelos de respuesta; `hasSameContentAs` | C1a | `lib/data/api/*` | catálogo → biblioteca → externos → descargas → `hasSameContentAs` | ídem; unitaria de R-M5 | — | — |
| C2a | cliente | `ArtworkStore`: fusión sin retroceso, sin `inherited`, `pendingIds` | C1a | `lib/state/artwork_store.dart` | fusión → `pendingIds` | ídem | — | — |
| C2b | cliente | Renovación en lote de tickets con `POST /media/tickets` | C2a | `lib/data/api/artwork_tickets.dart` | petición → fusión | ídem | — | — |
| C4 | cliente | BlurHash: decodificar y guardar en memoria | C1a | `lib/ui/blurhash_image.dart` | decodificar → memoria | ídem | — | **A2b** |
| C3 | cliente | `ImageProvider` y caché por `(artwork_id, perfil)`, con `Retry-After` | C2b | `lib/ui/artwork_provider.dart` | clave → disco → `Retry-After` | ídem | — | **A2b** |
| C5 | cliente | `ArtworkImage.server`: estados, fundido, movimiento reducido y perfil; el constructor actual sigue | C3, C4, C1h | `lib/ui/artwork_image.dart` | estados → perfil → fundido → movimiento reducido | ídem | — | — |
| C6 | cliente | Brillo propio con `ShimmerScope` | C5 | `lib/ui/artwork_shimmer.dart` | reloj → banda → paradas → RTL | ídem | — | — |
| C7 | cliente | `artwork.changed`, respaldo por *fetch-through*, `429` y relectura al reconectar | C2b, C3 | `realtime_events.dart`, almacén | evento → respaldo → reconexión → `429` | ídem | — | — |
| C8 | cliente | Tope del reproductor en tableta (§3.7) | — | `player_screen.dart` | tope | ídem | — | — |
| CW1 | cliente | Cableado: Home, catálogo y búsqueda (local, externa y páginas externas) | C1b, C2a, C5 | sus repositorios y pantallas | repositorios → pantallas | ídem; sin `Artwork(id:)` ni `artworkFor` en el área | — | — |
| CW2 | cliente | Cableado: biblioteca (y filas de playlist), historial, `recently_played` y Downloads | CW1 | ídem | repositorios → pantallas | ídem | — | — |
| CW3 | cliente | Cableado: reproductor, miniplayer, barra de reproducción y cola | CW2 | ídem | cola → reproductor → miniplayer | ídem | — | — |
| C9 | cliente | Retirada de lo que quede sin uso del modelo de la maqueta | CW3 | `lib/domain/artwork.dart` y restos | — | ídem; para si pasa de 10 ficheros | — | — |
| C-IT | test-verifier | §5 C-IT | C6, C7, C9 | `test/` del cliente | estados → brillo → caché → reconexión | rojo visto | — | — |
| D1 | docs | §7 al cierre | T4, T7, C-IT | ADR-0004, README, `overview.md` | — | — | — | — |

**54 piezas** (antes, 38): 4 de docs (A1, A2a, A2b, D1); 25 de servidor (S1a, S1b, S2, S3, S-ops, S4a,
S4b1, S4b2, S5a, S5b, S6a, S6b, S7a, S7b, S8a, S8b, S9a, S9b, S9c, S-bf1, S-bf2, S10, S11a, S11b, S12);
10 de `test-verifier` (T1, T2, T2m, T3a, T3b, T4, T5, T6, T7, C-IT); 15 de cliente (C1a, C1h, C1b, C2a,
C2b, C3, C4, C5, C6, C7, C8, CW1, CW2, CW3, C9).

**Orden:**
- **Servidor:** A1 → S1a → S1b → S2 → S3 → (A2a) → S-ops → S4a → S4b1 → S4b2 → S5a → S5b → T1 → S6a →
  S6b → S7a → S7b → T2 → T2m → S8a → S8b → S9a → T5 → S9b → S9c → T6 → S-bf1 → S-bf2 → T7 → S10 →
  T3a → S11a → S11b → T3b → S12 → T4.
- **Cliente, en paralelo:** C8 (ya) · C1a → C1h → C1b → C2a → C2b · (A2b) → C4 → C3 → C5 → C6 → C7 →
  CW1 → CW2 → CW3 → C9 → C-IT. **Todo desde C4 y C3, cableado incluido, espera a A2b.**
- **A2a y A2b** se solapan con todo.
- **S6a** no depende de nada y puede adelantarse en la fila del servidor, pero nunca va a la vez que otra
  pieza de servidor.
- **Nada bloquea A1:** puede empezar ya.

Después:
1. `code-reviewer` y `security-auditor` revisan el diff completo; el auditor, con la lista de piezas
   **Seg** y las condiciones de su auditoría de diseño.
2. Se cierran sus hallazgos.
3. Se reconstruye la imagen de `api` y `worker`.
4. Sólo entonces se entrega el paquete del owner (`milestone-gates.md`).

---

## 9. Trazabilidad

| Decisión | Pieza(s) | Dónde |
|---|---|---|
| D-245: BlurHash sacado de la miniatura y guardado | S4a, S4b2, C4, C5 | §1.4, §1.5 |
| D-245: caché por portada y perfil, no por URL | C3 | §3.3 |
| D-246.1: opción c | S10, S11a, S11b, C7 | §1.9, §1.10, [DA-2] |
| D-246.2: temporal salvo referencia; la fila y el BlurHash, para siempre | S12 | §1.11, [DA-3], [DA-4] |
| D-246.3: BlurHash quieto a los 5 s o si falla | C5, C6 | §3.5, §3.6 |
| D-246.4: excepción con movimiento reducido | A1, C5, C6 | §4 |
| D-247.1: original a 1280, sin ampliar | S5a, S7b | §1.5, §1.7 |
| D-247.2: escalera P1-P5 | S7a, C5 | §2.4, §3.5 |
| D-247.3: tope en tableta | C8 | §3.7 |
| D-247.4: artistas con `-p` y el mismo perfil | S1a, S5a | §1.1, §1.5 |
| D-247.5: mosaicos en P1-P4 | M28 | [DA-6] |
| O2: brillo sin tiempo mínimo visible | C6 | §3.6 |
| O3: caducidad y ticket sólo en integración | T2, T4 | §10 |

---

## 10. Borrador del paquete de prueba del owner (sólo escenarios)

Contra el servidor real, con la imagen de `api` y `worker` **reconstruida** (el servidor se hornea en la
imagen), en el emulador de móvil y en escritorio. Las órdenes son de PowerShell y se lanzan desde
`MeloraServer\`; la instancia es de desarrollo (`MELORA_ENVIRONMENT=development` en su `.env`).

```powershell
cd C:\Users\Joel\Documents\Melora\MeloraServer
docker compose build api worker
docker compose up -d
```

- **E1, portadas en todas partes.** Recorre Home, la búsqueda (pistas, álbumes y artistas), una página
  de álbum, una de artista, la biblioteca (álbumes guardados y artistas seguidos), **las filas dentro de
  una playlist**, **el historial**, **«escuchado recientemente»**, Downloads, el reproductor, el
  miniplayer, la barra de reproducción y la cola.
  **Ves:** la portada real en todos los sitios; los artistas en círculo y sin deformar; las playlists
  (su portada, no sus filas), todavía con iniciales (los mosaicos son M28).
- **E2, la primera vez.** Busca un artista que nunca hayas buscado.
  **Ves:** la lista sale con un difuminado del color de cada portada, casi a la vez que el texto, y
  después las portadas aparecen encima con un fundido corto. Las iniciales casi no se ven.
- **E3, servidor lento.** Pon el retraso de prueba y recrea la API:
  ```powershell
  $env:MELORA_ARTWORK_DEV_FETCH_DELAY_MS = "8000"
  docker compose up -d --force-recreate api
  ```
  Busca algo nuevo.
  **Ves:** el difuminado y, al rato, una línea brillante que lo recorre. Se para a los 5 s como mucho y
  el difuminado se queda quieto. Quita el retraso:
  ```powershell
  Remove-Item Env:MELORA_ARTWORK_DEV_FETCH_DELAY_MS
  docker compose up -d --force-recreate api
  ```
  **Ves:** las portadas que faltaban aparecen solas, sin tocar nada.
- **E4, volver a una portada.** Sal de la página y vuelve; luego cierra la app y ábrela.
  **Ves:** las portadas salen al instante, sin difuminado ni brillo.
- **E5, tableta y horizontal.** Emulador de tableta, en vertical y en horizontal.
  **Ves:** la portada del reproductor no ocupa todo el ancho y sigue nítida.
- **E6, movimiento reducido.** Activa «quitar animaciones» en Android y en Windows.
  **Ves:** el difuminado quieto, sin brillo, y la portada en seco, sin fundido.
- **E7, sin canal.** Con una lista recién abierta (busca algo nuevo), para la API un momento y vuelve a
  arrancarla:
  ```powershell
  docker compose stop api
  Start-Sleep -Seconds 10
  docker compose start api
  ```
  **Ves:** las portadas que faltaban llegan igualmente, sin salir de la pantalla.
- **E8, dos cuentas.** Abre las mismas páginas con otra cuenta.
  **Ves:** lo mismo, y la segunda vez sale al instante.
- **E9, artista sin imagen.** Abre un artista que no tenga foto en YouTube Music (o una pista suelta sin
  álbum ni artista con imagen).
  **Ves:** las iniciales, sin difuminado, sin brillo y sin un hueco gris.
- **Lo que el owner no puede probar, por decisión suya (O3):** la caducidad de 7 días y la renovación
  del ticket a las 24 h se comprueban **sólo** en integración (T4 y T2). No hay ajuste de desarrollo que
  los acorte.

---

## 11. Fuera de M27

- Mosaicos de playlists y mixes (M28, [DA-6]) y portada subida de playlist (D-10).
- Precalentamiento masivo en importaciones y en «Download all» (ADR-0007, «Qué queda abierto», punto 8).
- Administración: estadísticas, forzar la limpieza y reintentar las fallidas.
- **Limpieza de las persistentes sin referencias** (R-L6): la promoción no vuelve atrás, así que una
  carátula que perdió todos sus likes sigue persistente; la gracia de 30 días de D-59 llega con esa
  limpieza.
- Decodificación en un proceso aislado (`spawn`): sólo si se cumple un disparador de [DA-7].
- AVIF.
- El reproductor a un lado en tableta, al estilo de Spotify (D-247.3, mejora futura).
- La reconciliación `missing` completa (§8.5). El *fetch-through* ya trata `missing` como `pending`.

---

## Preguntas para el owner

Ninguna bloquea piezas.

- **O1 — pendiente.** ¿Los mosaicos son **M28** y van justo después de M27, o va antes M16?
  Recomendación del orquestador: M28 después de M16, porque mientras tanto las playlists se ven bien con
  las iniciales.
- **O2 — respondida (2026-10-25):** brillo **sin tiempo mínimo visible**, opción (a). Aplicado en §3.6.
- **O3 — respondida (2026-10-25):** la caducidad de 7 días y el ticket de 24 h se comprueban **sólo en
  integración**; no hace falta ajuste de desarrollo. Aplicado en §10.

---

## Cambios tras la revisión de diseño

Revisión: `docs/quality/m27-design-review.md`. Auditoría: `docs/quality/m27-design-audit.md`.

| Hallazgo | Resuelto en |
|---|---|
| R-H1 alias en la consulta de referencias | §1.11 (consulta con `COALESCE`), [DA-3], S12, T4 |
| R-H2 cadenas de alias | §1.5 colapso (compresión de caminos, superviviente bloqueada), §1.2, [DA-4], S5b, T1 |
| R-H3 migración del cliente y datos hasta el dominio | §0, §3.1 (C1a aditiva, recorrido por el almacén, CW1-CW3, C9), §3.5, §8 |
| R-M1 espera bajo carga | §1.5 (BlurHash en memoria, escritor por lotes, cola acotada), §1.9 (sin hueco no espera), T3a concurrente |
| R-M2 carrera del `upsert` | §1.5 (entrada deduplicada, CTE con FK diferida, transacción propia, `uuid4`), §1.2, S4b2 |
| R-M3 *fetch-through* y calendario | §1.7 S7b (sólo si reclamable, cupo, sin conexión), S7b |
| R-M4 canal que vuelve | §1.8 (renovación con estado), §1.10, §3.6 C7, C-IT |
| R-M5 `hasSameContentAs` | §0, §3.1 C1b, §5 |
| R-M6 cuerpo `track` por solicitante | §1.6, §4 tabla (ADR-0011 §8), A1, S8a |
| R-M7 huecos de integración | §5: T5, T6, T7; renovación en T2; vuelta tras desalojo en T4 |
| R-L1 condición del comodín | §1.8, ajustado a Aud-C8 |
| R-L2 `expires_at` derivable | §1.2 (sin columna), §1.11 |
| R-L3 estado de la superviviente | §1.5, §1.6, §2.2 |
| R-L4 «nunca se espera» | [DA-2] |
| R-L5 jsonb en descargas | §2.3, S9c |
| R-L6 persistentes sin referencias | §11 |
| R-L7 crecimiento de tablas | [DA-4] |
| R-L8 paquete del owner | §10 (E1 ampliado, E9, PowerShell en la preparación, E3 y E7) |
| R-S1..R-S8 troceado | §8: S4b1/S4b2, S5a/S5b, S6a/S6b, S7a/S7b, S9b/S9c, S-bf1/S-bf2, C1a/C1h + CW1-CW3 + C9, C2a/C2b |
| R-S9 medición de T2 | §5 y §8: T2m aparte |
| Dependencias | C7 depende de C3; S11a de S10; S12 de S5b; `NOTIFY` con un único dueño (`artwork_notify.py`, S4b2) y S11a dueña de la escucha |
| Procesos de la API | §0, §1.10 (sin tabla `UNLOGGED`), [DA-5] |
| M1 `Content-Encoding` | §1.3, S3 |
| M2 IPv6 / `is_global` | §1.1, §1.3, S1a, S3 |
| M3 presupuesto de disco | §1.5, §1.7, §1.11, S5a, S7b, S12 |
| M4 decodificación | [DA-7] (hilos acotados, riesgo aceptado, disparadores), §1.4, S4a, S4b2, S5a, A2a (versión) |
| M5 colas sin tope | §1.5, §1.9, §1.12, [DA-4], S4b2, S10, S-bf2 |
| M6 cola de derivados | §1.7, S7b |
| L1 renovación | §1.8, §1.7, §2.2, S6b, S7a |
| L2 límite por usuario | §1.7, S7a |
| L3 canal lateral | §6, riesgo aceptado |
| L4 conexión fijada | §1.3, S3 |
| L5 almacenamiento | §1.2, §1.4, §1.5, §1.7, S5a, S5b, S7b |
| Aud-C7 sesión viva | §1.7, S7a, T2 |
| Aud-C8 comodín | §1.7, §1.8, S6a |
