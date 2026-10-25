# M27 · Carátulas: BlurHash, portada servida por Melora y tamaños

Fecha: 2026-10-25. Decisiones del owner: **D-245**, **D-246**, **D-247** (al final de
`docs/discovery/open-questions.md`). Diseño base: **ADR-0007**, con las enmiendas que fija esta
especificación (§4) y que escribe la pieza A1. Análisis y medidas en los que se apoya, sin repetirlos:

- `docs/discovery/artwork-adr-vs-code.md`: dónde va la carátula (fichero:línea), traductores que
  pierden `thumbnails`, enmiendas propuestas, tickets, tiempo real y troceado inicial;
- `docs/discovery/artwork-loading-proposal.md`: recorrido aprobado (D-246);
- `docs/discovery/artwork-thumbnail-measurement.md`: formato del sufijo, bytes y tiempos;
- `docs/discovery/artwork-size-inventory.md`: 33 sitios, escalera y §7 de tableta (D-247);
- `docs/discovery/artwork-placeholder-research.md` §6: parámetros del brillo y accesibilidad.

Esta especificación **no re-decide** lo que el owner ya decidió: lo concreta y lo reparte en piezas.
Las seis decisiones técnicas que el orquestador delega en el arquitecto van en §4 con su motivo
(**[DA-n]**). Lo que necesita al owner está en «Preguntas para el owner» y no bloquea ninguna pieza.

---

## 0. Hechos de partida (medidos el 2026-10-25 sobre `main` en `22fb33f`)

Servidor:
- Última migración: **`0038_download_scheduler_worker_grants`**. La de M27 es **`0039`**.
- Ninguna tabla tiene `artwork_id` ni URL de origen (`0006_catalog.py:143-229`, `0029_external_library.py:57-59`).
- `"artwork": None` sale de un solo sitio para toda fila de TrackList (`interfaces/http/track_row.py:537`,
  `track_object_body`) y de los resúmenes de `routes/catalog.py:185/199/388`, `routes/search.py:129/141`,
  `routes/library.py:242/264` y `routes/playlists.py:286`. Inventario completo: análisis §1.1-§1.2.
- Los siete traductores de `providers/youtube_music.py` descartan `thumbnails` (análisis §2).
- `MediaResource.ARTWORK` existe (`media/ticket.py:63`). **La firma del ticket cubre el perfil**
  (`prf`, `ticket.py:149`) y hay un motivo `PROFILE_MISMATCH` (`:73`). Afecta a [DA-1].
- `authorize_audio_request` es la única guarda equivalente a sesión en `session_enforcement.py:120`,
  `capability.py:115-123` y `permission_enforcement.py:87`; AT-6 está en
  `tests/architecture/test_session_enforcement.py:270-288`.
- Bucles de fondo de la API: el precedente es `bulk-drainer`, que arranca en el *lifespan*
  (`interfaces/http/app.py:288`). Los de M27 siguen ese patrón; **el worker no interviene**, salvo lo
  que se dice en S2.
- `GET /api/v1/server` es público y está exento de la puerta de versión (`app.py:176`,
  `client_version_gate.py:30`). Ahí se publican los perfiles, que no son secretos.
- El 429 de YouTube Music que se trata hoy es el de la API (`providers/youtube_music.py:173`,
  `RateLimited`), y el freno de M15 es de descargas. El freno de búsqueda y catálogo quedó fuera de M15
  (`m15-queue.md` §11).
- No hay biblioteca de imagen en `pyproject.toml:14-32`; `httpx` sí está (`:32`).
- **Por verificar en S3:** que el `httpx` instalado admite la extensión `sni_hostname` (desde 0.23).
  Es la forma más sencilla de conectar a la IP comprobada con el SNI y el `Host` correctos.

Medido con portadas reales (`artwork-thumbnail-measurement.md`):
- El sufijo va tras el último `=`: `=w32-h32-l90-rj` (álbum) y `=w32-h32-p-l90-rj` (artista). ~1,1 KB en JPEG.
- 32 px en frío: mediana de 109 ms y p90 de 118 ms; sondas sueltas, 150-250 ms. Con la conexión abierta, ~31 ms.
- El proveedor no amplía: si se pide más que lo nativo, da lo nativo. Cero 429 en ~150 peticiones.

Cliente (C0, **hecha en esta especificación**; no es pieza):
- Los parsers de `artwork` son tolerantes: `catalog_responses.dart:824` y
  `library_saves_repository.dart:776` (`value is String ? value : null`), igual que el de `thumbnail` en
  `downloads_responses.dart:409`. **Un objeto da `null` sin romper.**
- Discriminadores por presencia de clave: `search_responses.dart:202` (`video_id` o `browse_id` ⇒
  externo) y `:408` (`track` ⇒ fila del catálogo). Ninguno mira `artwork`. Regla para todas las
  piezas: **el objeto `artwork` no añade `video_id`, `browse_id` ni `track` en ningún nivel donde se
  discrimine**, y no se quita ninguna de esas claves de donde ya están.
- **Por verificar en C1b:** `downloads_responses.dart:146` lee `json['track']` en las filas de
  descargas. La regla anterior lo cubre; C1b confirma si además discrimina.
- `realtime_events.dart:117-120`: un evento SSE de nombre desconocido da `null` y se descarta, así
  que `artwork.changed` es seguro para el cliente instalado.
- `downloads_responses.dart:601` compara `thumbnail` por igualdad: se sigue mandando `thumbnail: null`.
- **Por verificar en C1a:** que el parser del *handshake* (`handshake_repository.dart`) ignora las claves
  nuevas de `/api/v1/server`.
- La portada del reproductor es `min(ancho, alto)`, sin tope (`player_screen.dart:161`).

---

## 1. Servidor: qué construir

### 1.1 Del proveedor al dominio (S1a, S1b)

- Tipo nuevo `ImageRef{url, width, height}` en `providers/catalog.py`, y un campo
  `images: tuple[ImageRef, ...]` en `AlbumRef`, `ExternalArtistRef`, `AlbumDetail` y `ArtistPage` (S1a), y
  en `CandidateTrack`, la pista de género y `SongDetails` (S1b). Se rellena en los siete traductores del
  análisis §2.
- **Normalizador versionado**, `artwork_url_normalizer_version = 1`:
  - sólo `https`;
  - host en la lista permitida;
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
- `id uuid`;
- `content_hash text NULL`, con **índice único parcial** `WHERE content_hash IS NOT NULL`;
- `mime_type`, `width`, `height` y `byte_size`, los cuatro nullable;
- `kind` (`_ARTWORK_KINDS = ("cover", "artist")`; `generated_mosaic` llega con los mosaicos);
- `persistence` (`_ARTWORK_PERSISTENCE = ("temporary_ttl", "persistent")`, por defecto `temporary_ttl`);
- `state` (`_ARTWORK_STATES = ("pending", "available", "failed", "missing", "permanently_unavailable")`);
- `blurhash text NULL` (`CHECK char_length BETWEEN 6 AND 64`) y `blurhash_computed_at`;
- `first_seen_at`, `last_accessed_at` y `expires_at NULL`;
- `fetch_attempts int`, `next_attempt_at` y `fetch_claimed_until NULL` (lease);
- `evicted_at NULL`;
- `merged_into_id uuid NULL`, con FK a `artwork`: el alias del colapso por hash de ADR-0007 §1.

`artwork_source`:
- `id` y `artwork_id` FK;
- `provider` y `source_url_canonical`, con **único `(provider, source_url_canonical)`**;
- `url_normalizer_version` e `ingest_profile_version`;
- `fetched_at`, `last_verified_at`, `http_etag` y `state`.

Referencias, `uuid NULL` con FK `ON DELETE RESTRICT` (la fila `artwork` no se borra nunca):
`artist.artwork_id`, `album.artwork_id`, `track.artwork_id`, `followed_external_artist.artwork_id` y
`saved_external_album.artwork_id`. **No** `playlist.artwork_id`: la portada subida está fuera de v1 (D-10).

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

Va en el módulo Media y no usa Pillow. Son las reglas de ADR-0007 §3, concretadas:
- **Hosts permitidos:** `yt3.googleusercontent.com`, `lh3.googleusercontent.com`, `yt3.ggpht.com` y,
  según lo que mida S1b, `i.ytimg.com`. Sólo `https` y el puerto 443.
- **Origen de la URL:** **siempre** un `ImageRef` del proveedor, nunca una petición del cliente.
- **DNS:** resolución propia, que rechaza toda IP de bucle local, privada, de enlace local, CGNAT, ULA,
  de multidifusión, no especificada o de metadatos (`169.254.169.254`, `fd00:ec2::254`). **Se conecta a
  la IP comprobada**, con el SNI y el `Host` del nombre, para que una segunda resolución no cambie el
  destino (*DNS rebinding*).
- **Redirecciones:** se siguen a mano, 3 como mucho, y cada salto vuelve a pasar por host y DNS.
- **Entorno:** `trust_env=False` (sin proxies del entorno), sin cookies y sin más cabecera propia que
  un `User-Agent` fijo.
- **Topes:** lectura en streaming con corte duro en **64 KiB** para la miniatura y **2 MiB** para la
  portada. El `Content-Type` tiene que ser `image/*`, y el decodificador lo confirma después.
- **Tiempos:**
  - portada: 2 s para conectar y 5 s para leer;
  - miniatura en línea: lo que quede del presupuesto de [DA-2];
  - miniatura en segundo plano: 2 s.
- Para las pruebas, la lista permitida se puede inyectar **sólo en el constructor**. Nunca por
  configuración de producción.

### 1.4 Decodificador seguro y BlurHash (S4a)

Las dependencias las fija A2a (Pillow; BlurHash en paquete o propio).
- `Image.MAX_IMAGE_PIXELS = 4_000_000`, y `DecompressionBombWarning` se convierte en error.
- Las dimensiones se leen de la cabecera **antes** de decodificar. Se rechaza lo que pase de 2000 × 2000
  (128 × 128 en la miniatura).
- Formatos admitidos: JPEG, PNG y WebP. Se rechazan las imágenes animadas y las de varias páginas.
- Se rechaza la imagen si el formato detectado no coincide con el `Content-Type`.
- BlurHash de **4 × 3 componentes** (28 caracteres), calculado sobre la miniatura reducida a 32 px.
- Los derivados se recodifican, así que el EXIF no pasa a ellos. **El `original` nunca se sirve al
  cliente**: sólo los derivados (§1.7).

### 1.5 La ingesta en dos pasos (S4b, S5a)

**Paso 1, de la miniatura al BlurHash (S4b).**
- `upsert_sources(refs) -> {url_canonical: artwork_id}` hace un `INSERT … ON CONFLICT DO NOTHING` por
  lote y relee, en **una** ida y vuelta por respuesta.
- Para cada fila sin `blurhash`:
  - pide la miniatura reescribiendo el sufijo;
  - la decodifica en memoria;
  - guarda el `blurhash`;
  - descarta la imagen sin tocar disco.
- *Single-flight* por `artwork_id` dentro del proceso.
- Al terminar avisa por `melora_artwork` (§1.10).
- Si falla, la fila se queda sin BlurHash y el paso 2 lo vuelve a intentar. Un fallo de la miniatura no
  consume intentos de la portada.

**Paso 2, la portada buena (S5a).** Bucle `artwork-fetcher` del *lifespan*:
- **Reclamación:** filas con `state IN ('pending','failed') AND merged_into_id IS NULL AND
  next_attempt_at <= now() AND (fetch_claimed_until IS NULL OR fetch_claimed_until < now())`,
  ordenadas por `last_accessed_at DESC`, con `FOR UPDATE SKIP LOCKED` y una lease de 60 s. Así hay una
  sola descarga aunque haya varios procesos.
- **Cuándo corre:** se despierta en cuanto termina un paso 1, y si no, cada 10 s.
- **Qué pide:** el perfil de ingesta, `=w1280-h1280-l90-rj`, o `=w1280-h1280-p-l90-rj` para artistas
  (D-247.1 y D-247.4). Si la fila no tiene BlurHash, lo calcula también desde esta imagen.
- **Dónde lo deja:** en un temporal, que se publica con `rename` en
  `/data/media/artwork/<h[0:2]>/<h>/original.<ext>`.
- **Si `content_hash` ya existe en otra fila:** se publica la superviviente, esta fila pasa a
  `merged_into_id` y sus `artwork_source` se repuntan. **El id antiguo no se borra** (ADR-0007 §1).
- **Reintentos** con espera creciente: 1 min, 5 min, 30 min, 2 h y 12 h. Tras 6 intentos, o tras 2
  `404` seguidos en todas sus fuentes, la fila pasa a `permanently_unavailable`. Al terminar, avisa por
  `melora_artwork`.

**Filas fusionadas** (`merged_into_id IS NOT NULL`):
- conservan el `state` que tenían al fusionarse y no vuelven a cambiar;
- **nunca** las elige ninguna reclamación (paso 1, paso 2, S-bf), ni el desalojo de S12, porque sus
  bytes son los de la superviviente;
- quien las lee sigue el alias un salto (§1.6, §1.7).

**Retraso de prueba** para el paquete del owner (§10 E3): `ARTWORK_DEV_FETCH_DELAY_MS`.
- Sólo se lee si el entorno es de desarrollo, con la misma bandera que ya separa desarrollo de
  producción.
- En producción se ignora y se registra un aviso al arrancar.
- No es un ajuste de configuración normal: así no hay un modo de hacer lento el servidor al que se
  llegue en producción.

### 1.6 Cadena de resolución y objeto `artwork` (S8a, S8b)

- **Cadena** (ADR-0007 §5): `track.artwork_id → album.artwork_id → artista principal.artwork_id → null`.
  - Se toma el **primer eslabón no nulo cuyo `state` no sea `permanently_unavailable`**.
  - Se sigue `merged_into_id` un salto como mucho.
  - `inherited` dice de qué eslabón salió.
- La cadena se resuelve **en la misma consulta** que ya lee las filas, con un `LEFT JOIN` a `artwork`
  por eslabón. Nunca con una consulta por fila.
- **`last_accessed_at`** se escribe **en lote después de responder**, y sólo si tiene más de un día.
  El TTL de 7 días no necesita más precisión, y una escritura por fila en cada lista sería el coste
  dominante.

### 1.7 Ruta de bytes `GET /api/v1/media/artwork/{artwork_id}/{profile}` (S7)

- **Autorización:** `?ticket=` (§1.8) o `Authorization: Bearer` con sesión viva.
  - `profile` debe estar en el conjunto cerrado y `artwork_id` debe ser un UUID; si no, `404` sin tocar
    disco.
  - Se autoriza contra el `artwork_id` **pedido**. Después se sigue `merged_into_id` un salto y se
    sirven los bytes de la superviviente.
- **`available`:** el derivado WebP del perfil se genera de forma perezosa desde el `original`:
  - en un hilo, 2 a la vez por proceso, con *single-flight* por `(hash, perfil)`, a un temporal y con
    `rename`;
  - **nunca se amplía**: si el original es menor que el perfil, el derivado sale al tamaño del
    original;
  - `ETag: "<content_hash>-<perfil>"`, y `304` con `If-None-Match`;
  - `Cache-Control: private, max-age=<segundos que le quedan al ticket>, immutable` (con Bearer, 86400).
    Enmienda los 604800 de ADR-0007 §9 y sigue la regla del audio (`media_audio.py:49-53`).
- **`pending`/`failed`:** *fetch-through* con *single-flight* y una espera de **3 s** como mucho
  (ADR-0007 §10). Si llega a tiempo, sirve el derivado; si no, `404` con el código `artwork.pending` y
  `Retry-After: 5`.
- **`permanently_unavailable`:** `404` con el código `artwork.unavailable`, sin `Retry-After`.
- **Límite por sesión:** **600/min** con el limitador existente, para que no sirva para barrer el
  catálogo (ADR-0007 §9). T2 mide si basta (§3.6).
- `ticket=` se redacta en los registros, como en el audio.

### 1.8 Ticket de artwork (S6)

- `mint_artwork_ticket(user_id, session_id, artwork_id, now)` emite un ticket con `res=artwork`,
  `rid=artwork_id`, TTL de **24 h** (ADR-0006 §9) y `prf` igual a la constante `"*"` ([DA-1]).
- `verify_media_ticket` acepta `prf="*"` **sólo** si `res=artwork`. El audio sigue exigiendo que el
  perfil coincida exactamente, y una unitaria demuestra que un ticket de audio con `"*"` se rechaza.
- `authorize_artwork_request` lee `artwork_id` y `profile` del camino y exige sesión, **no**
  `playback.use`. Se registra en las tres puertas de §0 y en AT-6.
- **Renovación:** `POST /api/v1/media/tickets` acepta `kind: "artwork"` con `artwork_ids` (de 1 a 200).
  - No pide `playback.use`.
  - Devuelve `{artwork_id, url, expires_at}` por cada id que exista.
  - Un id desconocido recibe la misma respuesta que uno conocido sin bytes, para que no se puedan
    enumerar.

### 1.9 Espera acotada a las miniaturas (S10) — [DA-2]

En las respuestas de §2.3, antes de serializar:
1. Se reúnen las filas de la respuesta cuyo `artwork` no tiene `blurhash` ni ha fallado su miniatura
   en los últimos 10 min. Se toman **las 24 primeras** en el orden de la respuesta, que son las que
   están en pantalla.
2. Se lanzan sus pasos 1, **8 a la vez por respuesta** y dentro del limitador global de [DA-5]. Se
   espera un máximo de **400 ms de reloj para toda la respuesta**, no por fila, y **fuera de cualquier
   transacción** de base de datos.
3. Las que terminan a tiempo salen con su BlurHash. Las demás salen con `blurhash: null` y **siguen en
   segundo plano, sin cancelarse**; su aviso llega por `artwork.changed` (§1.10).
4. Si el limitador de hosts está frenado ([DA-5]), no se espera nada.

### 1.10 Tiempo real: `artwork.changed` (S11a, S11b)

- **Canal** `NOTIFY melora_artwork`, con el `artwork_id` como carga útil. Avisan el paso 1, el paso 2 y
  el paso a `permanently_unavailable`. **No se confía en la carga**: la escucha relee las filas en lote
  cada 250 ms (regla m19 §147).
- **Registro de interés por sesión**, en memoria y por proceso:
  - al construir una respuesta para una sesión, se anotan las carátulas que salen sin `blurhash` o en
    `pending`;
  - cada anotación dura 10 min, con un máximo de 2000 ids por sesión (se descartan las más antiguas).
- **Entrega:** el *hub* manda `artwork.changed` **sólo** a los streams cuya sesión tenía anotado el id,
  y lo borra del registro cuando el estado es definitivo (`available` o `unavailable`). La URL se firma
  **en cada stream**, con su usuario y su sesión.
- **Por verificar en S11a (primer punto del informe):** cuántos procesos tiene la API en compose. Si hay
  más de uno, la respuesta y el stream pueden caer en procesos distintos. Entonces el registro pasa a
  una tabla `UNLOGGED` `artwork_interest(session_id, artwork_id, until)`; es un cambio dentro de la
  pieza, no del contrato.
- **Sin canal**, el cliente recurre al *fetch-through* (§3.6). Ninguna carátula se sondea en bucle.

### 1.11 Limpieza y promoción (S12) — [DA-3]

Bucle `artwork-janitor` del *lifespan*: cada hora, en lotes de 500, y siempre con
`merged_into_id IS NULL`.

1. **Promoción.** Pasan a `persistent` las filas `temporary_ttl` que tengan alguna referencia, **estén
   caducadas o no** (análisis §3.4):
   - `track_like`, `playlist_item`, `listen` y `track_asset` promocionan **todos** los eslabones no
     nulos de la cadena de la pista (pista, álbum y artista principal);
   - `saved_album` promociona `album.artwork_id`;
   - `followed_artist` promociona `artist.artwork_id`;
   - `saved_external_album` y `followed_external_artist` promocionan su propio `artwork_id`.

   La promoción va en un solo sentido: una carátula nunca vuelve a temporal.

   **`display_snapshot.artwork_id` no cuenta como referencia.** Un ítem que se descarga llega a
   `track_asset` y se promociona por ahí. Uno que no se descarga se queda temporal a propósito, y si
   se desaloja vuelve con su BlurHash.
2. **Desalojo.** Para cada fila `temporary_ttl` con `expires_at < now()`, o por LRU si se supera el
   presupuesto (ADR-0007 §8.4):
   1. `SELECT … FOR UPDATE` de la fila;
   2. **la referencia se vuelve a comprobar en la misma sentencia** (`… AND NOT EXISTS (…)`, con la
      misma consulta del paso 1);
   3. se ponen `state='pending'`, `content_hash=NULL`, `evicted_at=now()` y `fetch_attempts=0`;
   4. `COMMIT`;
   5. **sólo entonces** se borran el `original` y los derivados.

   La fila, sus fuentes y su `blurhash` se quedan **siempre** (D-246.2).
3. **Caducidad:** `expires_at = last_accessed_at + 7 días` (D-59). Si alguien vuelve a ver la carátula,
   el BlurHash sale al instante de la base de datos y el paso 2 vuelve a bajar sólo la portada.

### 1.12 Catálogo existente y materialización (S-bf)

Las entidades que ya están en el catálogo (las 13 pistas reales, con sus álbumes y artistas) no tienen
URL de origen. Hacen falta dos cosas:
- **Que la materialización copie el `ImageRef`** al crear o actualizar `track`, `album` o `artist`, con
  el `upsert_sources` de S4b.
- **Una resolución perezosa** para las que tienen `artwork_id NULL`:
  - al servirlas se encolan en memoria, sin duplicados;
  - un bucle del *lifespan* llama a `get_album`, `get_artist` o `get_song_details` a **1 llamada cada
    2 s**;
  - son llamadas a la **API** de YouTube Music, así que respetan su `RateLimited` y paran 10 min si
    salta.

  Primer punto del informe: qué identificador del proveedor guarda cada tabla.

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
| `artwork_id` | uuid | Siempre presente. Junto con el perfil, es la clave de la caché del cliente |
| `state` | `available` \| `pending` \| `unavailable` | Vocabulario de la red (§2.2). Un valor desconocido se trata como `pending` |
| `blurhash` | cadena o `null` | `null` hasta que exista; su llegada se anuncia con `artwork.changed` |
| `inherited` | `none` \| `album` \| `artist` | Eslabón de la cadena del que salió. Es de la **referencia**, no de la carátula |
| `url` | cadena o `null` | Plantilla con el literal `{profile}`. Presente si `state ∈ {available, pending}`; `null` si `unavailable` |
| `expires_at` | ISO-8601 o `null` | Caducidad del ticket de `url` |

Si la cadena no da nada, se manda `"artwork": null`, como hoy, y el cliente pinta iniciales.

**Por qué esta forma:**
- **`artwork_id` y no `id`.** Es el nombre de ADR-0011 §7 y sigue la costumbre de su §8 (`album_id`,
  `artist_id`). Además evita confundirlo con el `id` de la pista o el álbum que lo contiene. Cubre el
  requisito «id» con el nombre que el contrato ya usa.
- **Un ticket por fila, con `{profile}` en plantilla, y no uno por perfil.** Los perfiles son versiones
  de **la misma** imagen: quien puede ver una puede ver todas. Firmar cinco tickets por fila
  multiplicaría por cinco el peso de las listas (ADR-0011, línea 603). Como la firma actual cubre `prf`
  (§0), la carátula usa `prf="*"`, y sólo con `res=artwork` (§1.8).
- **Se firma también en `pending`.** Es lo que permite el respaldo del *fetch-through* de 3 s cuando el
  canal está caído (propuesta §2.4). Corrige una línea del análisis §3.5 («sólo si hay bytes
  servibles»), que dejaba ese respaldo sin URL. Cuesta un HMAC por fila, que es barato.
- **Sin `profiles` por fila:** se publican una vez en `/api/v1/server` (§2.4), como pedía ADR-0007 §9.
- **Sin `kind`:** el cliente ya sabe si dibuja un artista (círculo) o un álbum. Es una columna de la base
  de datos, no un dato de interfaz.
- **Sin `width`/`height`**, aunque estaban en ADR-0011 §7: el cliente dibuja en su caja con
  `BoxFit.cover` y elige el perfil por su tamaño, no por el del original. Mandarlos sería publicar un
  dato que nadie usa.
- **Compatibilidad:** los parsers instalados dan `null` con un objeto (§0), y ninguno elige tipo por la
  presencia de `artwork`. El objeto no contiene `track`, `video_id` ni `browse_id`.

### 2.2 Del estado interno al de la red

| Interno (`artwork.state`) | Red |
|---|---|
| `available` | `available` |
| `pending` (también una fila desalojada) | `pending` |
| `failed` (con reintentos pendientes) | `pending` |
| `missing` | `pending` |
| `permanently_unavailable` | `unavailable`. Casi nunca llega: la cadena salta al siguiente eslabón |

### 2.3 Dónde va el objeto y quién espera

| Payload | Pieza | ¿Espera acotada ([DA-2])? |
|---|---|---|
| `track` y `track.album` (`track_row.py:504/537`): catálogo, biblioteca, playlists, historial y búsqueda local | S8a | Sí |
| Resúmenes y detalle de álbum y artista (`catalog.py`), búsqueda local, biblioteca y `recently_played` | S8b | Sí |
| Búsqueda externa y páginas externas (cabecera, filas, álbumes, singles y relacionados) | S9a | Sí |
| Biblioteca externa (`external_library.py`) | S9b | Sí |
| `display_snapshot` de descargas: se guarda `artwork_id` en el jsonb; la fila de `/me/downloads` y de `downloads.*` lleva el objeto resuelto al leer, y se sigue mandando `thumbnail: null` | S9b | **No** |
| Resumen de playlist | — | Sigue en `null` hasta los mosaicos ([DA-6]) |
| `downloads.snapshot`/`changed` y `artwork.changed` | — | **Nunca** |

**`downloads.changed` no puede ver cambios donde no los hay.** El ticket lleva un *nonce*, así que cada
lectura firma una URL distinta. El *hub* calcula el delta **sin** `artwork.url` ni `artwork.expires_at`
(S9b); si no, cada lectura parecería un cambio en todas las filas.

### 2.4 Perfiles en `GET /api/v1/server`

```json
"artwork_profiles": [
  {"name": "p1", "max_px": 192}, {"name": "p2", "max_px": 320}, {"name": "p3", "max_px": 480},
  {"name": "p4", "max_px": 720}, {"name": "p5", "max_px": 1200}
]
```

Es la escalera de D-247.2. Los nombres son opacos: el cliente nunca codifica cifras (ADR-0007 §9). Lo
publica S7.

### 2.5 Evento `artwork.changed`

```json
{"data": {"items": [
  {"artwork_id": "…", "state": "available", "blurhash": "…", "url": "…{profile}?ticket=…",
   "expires_at": "…"}
]}}
```

- **50 elementos por evento como mucho.** Cada uno ocupa ~450 B (36 del id, 28 del BlurHash, ~250 de la
  URL con ticket, más las claves). Un evento lleno pesa ~22 KB, muy por debajo del tope de 64 KiB que
  el cliente pone a los eventos que no son `downloads.*` (m19 §267). Si hay más, se mandan varios
  eventos.
- Los elementos tienen **la misma forma** que el objeto de §2.1, **sin `inherited`**, que es de la
  referencia y no de la carátula.

### 2.6 Errores de la ruta de bytes

- `404 artwork.pending` + `Retry-After: 5`.
- `404 artwork.unavailable`.
- `401`: ticket o sesión inválidos. Los motivos de `ticket.py:69-75` no llegan al cuerpo.
- `429`: límite por sesión, con `Retry-After`.

---

## 3. Cliente: qué construir

### 3.1 Modelo y parsers (C1a, C1b)

- Se sustituye `Artwork` (`lib/domain/artwork.dart:6`, de la maqueta) por
  `{artworkId, state, blurhash, inherited, urlTemplate, expiresAt}`.
- Un único `Artwork.tryParse(Object?)`: una cadena o un objeto sin `artwork_id` dan `null`, y un
  `state` desconocido da `pending`.
- Los perfiles se leen del *handshake*. Si no hay perfiles (servidor antiguo), no se piden imágenes y
  quedan el BlurHash o las iniciales.
- C1b sustituye los parsers de:
  - `catalog_responses.dart` (130/243/348/713);
  - `library_saves_repository.dart` (144/452);
  - las filas externas de `search_responses.dart` y `external_page_repository.dart`;
  - `downloads_responses.dart:409`, que pasa a leer `artwork`.

### 3.2 Almacén de carátulas (C2)

- `ArtworkStore`, indexado por `artwork_id`.
- Al fusionar no se retrocede: `available` gana a `pending`, y un `blurhash` no se borra con un `null`.
- `inherited` **no** se guarda en el almacén: va con la fila que contiene la referencia. Por eso
  `artwork.changed` no lo trae y la fusión no lo toca.
- Los tickets que caducan en menos de 1 h se renuevan en lote al usarlos, con `POST /media/tickets`.

### 3.3 Caché de imagen (C3)

- `ImageProvider` propio cuya clave es `(artwork_id, perfil)`, **nunca la URL** (D-245). Así un ticket
  nuevo no vuelve a descargar la imagen ni a encender el brillo.
- La caché en disco y su tope los fija A2b.

### 3.4 BlurHash (C4)

Se decodifica a 32 × 32 y se guarda en memoria por la cadena. La dependencia la decide A2b.

### 3.5 `ArtworkImage` (C5) y elección de perfil

- **Qué se pinta en cada estado:**

  | Estado | Se pinta |
  |---|---|
  | `artwork` nulo, o sin BlurHash | Iniciales (D-41) |
  | `pending` con BlurHash | BlurHash |
  | Portada lista | Portada con un fundido de 200 ms sobre el BlurHash |
  | `unavailable` | BlurHash quieto si lo hay; si no, iniciales (D-246.3) |

- **Sin fundido:** si la imagen llega de forma síncrona (`wasSynchronouslyLoaded`), o con movimiento
  reducido (`disableAnimations` **o** `reduceMotion`), la portada sale en seco.
- **Perfil:** el menor con `max_px ≥ lado lógico mayor × devicePixelRatio`, o el mayor si ninguno llega.
  Se calcula dentro de `ArtworkImage` con las restricciones de su caja, así que **no hay que tocar los
  33 sitios**.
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
- **Sin tiempo mínimo visible:** es la opción (a) de la investigación §6.3 (ver la pregunta O2).

**La llegada de la portada (C7):**
- `artwork.changed` actualiza el almacén.
- **Sin canal conectado**, una carátula `pending` pide su URL en el momento (*fetch-through*) y respeta
  `Retry-After`, con 3 intentos como mucho por carátula y sesión de la app.
- **Con el canal conectado**, se espera al evento y sólo se hace **una** petición de respaldo, a los 5 s.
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
- El ticket lleva `prf="*"`, sólo para artwork.
- Los motivos están en §2.1.

**[DA-2] Excepción escrita a ADR-0007 §10** (D-246.1, opción c).
- **Qué se espera:** sólo la **miniatura**, y sólo en las filas sin BlurHash.
- **Cuánto:** **400 ms de reloj por respuesta**, con **8 a la vez** y **24 filas** como mucho. Lo que no
  llega se manda por evento, sin cancelarse.
- **Por qué 400 ms:**
  - una miniatura en frío tiene un p90 de 118-160 ms, así que con 8 a la vez y la conexión reutilizada
    caben 24 en 2-3 idas y vueltas;
  - es una décima parte del presupuesto de clic de 5 s de ADR-0020 §6.1;
  - no llega al segundo a partir del cual Fluent pide un indicador.
- La portada buena **nunca** se espera en la ruta de petición.

**[DA-3] La promoción va en la pasada de limpieza, no en la escritura.** Se confirma la opción (b) del
análisis §3.4.
- **Lo que se garantiza:** una carátula que tiene referencia **cuando se evalúa la sentencia de
  desalojo** no pierde nunca su fichero. La comprobación va en la misma sentencia que la marca, y el
  fichero se borra **después** del `COMMIT`.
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
- No se reutiliza `missing`: es la anomalía de la reconciliación (un fichero que falta sin esperarlo,
  §8.5) y tiene que seguir significando eso.
- **Matiz a la invariante de ADR-0007 §1**, que escribe A1: «una fila **con** bytes no cambia de bytes;
  una `temporary_ttl` desalojada puede volver con otro `content_hash` si el proveedor recodificó la
  imagen; una `persistent`, nunca».
  - Es seguro porque una temporal no puede componer mosaicos ([DA-3]).
  - En el cliente, la caché por `(artwork_id, perfil)` puede seguir mostrando los bytes anteriores,
    que son la misma portada.

**[DA-5] Los hosts de imagen tienen su propio ritmo, separado del freno de 429.**
- **Por qué separado:** `yt3`/`lh3.googleusercontent.com` son otros orígenes, no la API de YouTube Music,
  y se midieron cero 429 en ~150 peticiones.
- **`ImageHostLimiter`, por proceso:**
  - 12 peticiones simultáneas, 8 de ellas reservadas para miniaturas y 4 para portadas;
  - 20 peticiones por segundo como mucho;
  - con un 429, un 403 o un 5xx frena 30 s, y el freno se duplica en cada repetición hasta 10 min.
- **Nunca** alimenta `scheduler_health` ni frena las descargas, y el freno de descargas tampoco frena las
  imágenes.
- Enmienda ADR-0007 §3.6: el «*pacing* por proveedor» se aplica **por host de imagen**.
- Sólo la resolución perezosa de S-bf llama a la API de YouTube Music, y ésa sí respeta `RateLimited`.

**[DA-6] Los mosaicos quedan fuera de M27.**
- Las playlists siguen con `artwork: null` y las iniciales.
- El siguiente número libre es **M28**, porque el más alto usado es M27 (`open-questions.md:4176`). Se
  propone para «Mosaicos de playlists y mixes»: ADR-0007 §6/§6.1, perfiles P1-P4 (D-247.5) y promoción
  de las componentes en la misma transacción.
- El owner confirma el número y el orden (pregunta O1).

**Enmiendas que escribe A1:**

| ADR | § | Enmienda |
|---|---|---|
| 0007 | §1 | `blurhash`, `blurhash_computed_at`, `evicted_at`, `merged_into_id` y lease; `content_hash` nullable con índice único parcial; sin `local_storage_reference`; matiz de la invariante ([DA-4]) |
| 0007 | §2 | Perfil de ingesta de 1280 y escalera 192/320/480/720/1200 (D-247); normalizador v1 |
| 0007 | §3 | Ingesta en dos pasos; topes de la miniatura (64 KiB, 128 px); `ImageHostLimiter` ([DA-5]) |
| 0007 | §7 | Temporal salvo referencia privada (D-246.2); promoción en la pasada ([DA-3]), salvo los mosaicos |
| 0007 | §8.1 | La fila y el BlurHash no se borran nunca; tras desalojar, `pending` ([DA-4]) |
| 0007 | §9 | Forma de §2.1; `max-age` igual a lo que le queda al ticket; el cliente guarda en caché por `(artwork_id, perfil)` |
| 0007 | §10 | Excepción de [DA-2]; BlurHash quieto en vez de iniciales (D-246.3) |
| 0011 | §7 | Forma de §2.1 (sin `width`/`height`); `POST /media/tickets` con `kind: "artwork"`; `artwork_profiles` en `/api/v1/server` |
| 0009 / 0027 | catálogo / canal | `artwork.changed`, canal `melora_artwork` y entrega según el registro de sesión |
| 0006 | §9 | `prf="*"` sólo con `res=artwork` |
| guía de UI | R7/R11 | Excepción de D-246.4: con movimiento reducido, en las carátulas «cargando» y «falló» se ven igual |

---

## 5. Pruebas

**Unitarias, dentro de cada pieza:**
- **S1:** respuestas grabadas con `thumbnails`.
- **S3:** IPs prohibidas (v4 y v6), *rebinding*, cuatro redirecciones, corte de bytes y host fuera de la
  lista.
- **S4a:** bomba de descompresión (un PNG de 10 000 × 10 000 comprimido), `Content-Type` falso, GIF
  animado, dimensiones excesivas y BlurHash estable.
- **S5a:** una fila fusionada no se reclama; el retraso de prueba se ignora fuera de desarrollo.
- **S6:** un ticket de audio con `prf="*"` se rechaza; AT-6.
- **S12:** la consulta de referencias con cada tabla, y la cadena heredada (un like a una pista sin
  portada propia promociona la del álbum).

**Integración** (`test-verifier`, contra `melora_ci` y con un **servidor de imágenes falso** en local,
inyectado en el constructor del cliente anti-SSRF):

| Pieza | Qué prueba | Rojo que hay que ver |
|---|---|---|
| T1 | Pasos 1 y 2: BlurHash guardado, fichero publicado, colapso por hash con alias, reintentos y `permanently_unavailable` | Mutación: no seguir `merged_into_id` |
| T2 | Ticket y ruta: `401`, `304`, `404 pending` con `Retry-After`, *fetch-through* dentro de 3 s y límite por sesión (mide si 600/min aguanta Home → búsqueda → álbum en frío) | Mutación: aceptar `prf="*"` en audio |
| T3a | Espera acotada: con el servidor falso lento, la respuesta sale en ≤ 400 ms + ε y el BlurHash aparece después en la fila | Mutación: esperar sin tope |
| T3b | `artwork.changed` llega sólo a la sesión interesada; dos usuarios; URL firmada con la sesión del stream | Mutación: enviarlo a todos |
| T4 | Una temporal caduca y se desaloja conservando la fila y el BlurHash; una con referencia (también heredada) se promociona y no se borra | Mutación: quitar el `NOT EXISTS` de la sentencia de desalojo |
| C-IT | Widget: iniciales → BlurHash → brillo a los 300 ms → portada con fundido; apagado a los 5 s; movimiento reducido; un ticket nuevo no vuelve a pedir la imagen | Mutación: clave de caché por URL |

En todas: **se revierte la mutación antes de informar** y se pega la salida roja.

---

## 6. Seguridad

- **SSRF (S3):** lista permitida; DNS fijado a la IP comprobada; redirecciones comprobadas; sin proxies
  del entorno; la URL sale sólo del proveedor. La lista inyectable existe sólo en el constructor, para
  las pruebas.
- **Imágenes no confiables (S4a, S5a, S7):**
  - píxeles y bytes con tope antes de decodificar;
  - sólo tres formatos, y nada animado;
  - los derivados se recodifican y el original no se sirve nunca;
  - el redimensionado va en un hilo y con tope de concurrencia, para que una imagen de 2000 × 2000 no
    tumbe la API.
- **Tickets y autorización (S6, S7, S8a):**
  - `prf="*"` sólo para artwork, y la carátula pide sesión, no `playback.use`;
  - la guarda está registrada en las tres puertas y en AT-6;
  - un ticket por usuario, sesión y carátula, autorizado contra el id pedido antes de seguir el alias;
  - `profile` e id validados antes de tocar disco;
  - límite por sesión;
  - `ticket=` redactado en los registros;
  - la URL de origen no llega nunca al cliente.
- **Privacidad (S11b, S12):**
  - `NOTIFY` lleva sólo el `artwork_id` de una fila compartida y no decide nada;
  - el registro de interés es por sesión, así que nadie sabe qué carga otro usuario;
  - la pasada de limpieza sólo devuelve ids de `artwork`;
  - la fila `artwork` no tiene dueño, y ni `persistence` ni `last_accessed_at` salen nunca por la API,
    porque revelarían que *alguien* le dio like.
- **Disco:** temporal y `rename`; rutas derivadas del hash (hexadecimal comprobado), nunca de la entrada.
- **Retraso de prueba (S5a):** sólo en desarrollo; en producción se ignora y avisa.

---

## 7. Documentación

- **A1**, antes de S2: las enmiendas de §4.
- **D1**, al cierre:
  - ADR-0004 §8: las rutas del backup (`**/original.*` de las persistentes, sin los derivados) y la
    condición de D-79;
  - `MeloraServer/README.md`: los ajustes nuevos (`artwork_storage_budget`, TTL y límites);
  - `docs/architecture/overview.md`: los tres bucles nuevos del *lifespan*.

---

## 8. Piezas (una por encargo)

- **Prioridad dentro de cada encargo:** **informe primero** (si se queda sin turnos, lo dice en la primera
  línea) → implementación → unitarias. La integración va siempre aparte, para `test-verifier`.
- **Servidor:** una pieza a la vez.
- **Cliente:** en secuencia entre sí y **en paralelo con cualquier pieza de servidor**.
- **`test-verifier`** no se solapa con piezas de servidor, porque comparten `melora_ci`.

Columnas: **Seg** = necesita revisión de seguridad específica. **ADR** = la bloquea un ADR de dependencia.

| # | Lado | Pieza | Depende de | Ficheros | Prioridad interna | Hecho cuando | Seg | ADR |
|---|---|---|---|---|---|---|---|---|
| A1 | docs | Enmiendas de §4 a ADR-0007/0011/0009/0027/0006 y a la guía de UI | esta spec | ADRs, `ui-feedback-guide.md` | 0007 → 0011 → resto | escritas y cruzadas | — | — |
| A2a | docs (Opus) | ADR de dependencias del servidor: Pillow (licencia, ruedas, `libwebp` en la imagen) y BlurHash (paquete o propio) | — | `docs/decisions/00xx-*.md` | Pillow → BlurHash | aceptado por el owner | — | — |
| A2b | docs (Opus) | ADR de dependencias del cliente: decodificador de BlurHash y caché en disco (propia o `cached_network_image` con `cacheKey`), comprobados en Windows y Android | — | `docs/decisions/00xx-*.md` | BlurHash → caché | aceptado por el owner | — | — |
| S1a | servidor | `ImageRef` y normalizador v1; traductores de álbum y artista (4 tipos) | A1 | `providers/catalog.py`, `providers/youtube_music.py`, unitarias | normalizador → álbum → artista | unitarias + arquitectura verdes | — | — |
| S1b | servidor | Traductores de pista (3 tipos); **antes, medir** el host de `get_song_details` | S1a | ídem | medición → pistas → `SongDetails` | ídem | — | — |
| S2 | servidor | Migración 0039 (§1.2), enums de dominio y `_PINNED`; **antes, comprobar** dónde corre la materialización | A1 | `migrations/versions/0039_artwork.py`, enums de dominio en `media/`, prueba de enums | tablas → FK → enums → permisos → bajada | subida/bajada/subida y **batería completa** verdes | — | — |
| S3 | servidor | Cliente HTTP anti-SSRF (§1.3); **antes, comprobar** `sni_hostname` en el `httpx` instalado | A1 | `media/image_fetch.py`, unitarias | DNS → conexión fijada → redirecciones → topes | unitarias verdes | **Sí** | — |
| S-ops | servidor | Dockerfile con Pillow y WebP; reconstruir `api` y `worker`; pegar `features.check('webp')` | A2a | `Dockerfile`, `pyproject.toml` | dependencia → imagen → comprobación | salida pegada | — | **A2a** |
| S4a | servidor | Decodificador seguro y BlurHash (§1.4) | S-ops | `media/image_decode.py`, unitarias | topes → formatos → BlurHash | unitarias verdes, bomba incluida | **Sí** | **A2a** |
| S4b | servidor | Paso 1: `upsert_sources`, de la miniatura al BlurHash, *single-flight* y `ImageHostLimiter` ([DA-5]) | S2, S3, S4a | `media/artwork_store.py`, `media/artwork_ingest.py` | `upsert` → miniatura → limitador | unitarias verdes | — | — |
| S5a | servidor | Paso 2: bucle `artwork-fetcher`, lease, ingesta a 1280, `rename`, colapso con alias, reintentos, filas fusionadas fuera; retraso de prueba sólo en desarrollo (§1.5) | S4b | `media/artwork_ingest.py`, `app.py` (*lifespan*) | reclamación → descarga → publicación → colapso → reintentos → retraso de prueba | ídem | **Sí** (decodificador en la ruta real) | — |
| T1 | test-verifier | §5 T1 | S5a | `tests/integration/test_artwork_ingest.py` | paso 1 → paso 2 → colapso → fallos | rojo visto | — | — |
| S6 | servidor | Ticket de artwork, `authorize_artwork_request`, tres puertas, AT-6 y renovación | — | `media/ticket.py`, `interfaces/http/media_authorization.py`, `routes/media_tickets.py`, arquitectura | `mint`/`verify` → guarda → puertas → POST | unitarias + arquitectura verdes | **Sí** | — |
| S7 | servidor | Ruta de bytes (§1.7) con alias, derivados perezosos y `artwork_profiles` en `/api/v1/server` | S5a, S6 | `routes/media_artwork.py`, `media/derivatives.py`, `routes/server.py` | autorización → alias → derivado → *fetch-through* → caché HTTP → límite | ídem | **Sí** | — |
| T2 | test-verifier | §5 T2 | S7 | `tests/integration/test_artwork_route.py` | `401` → `304` → `404 pending` → límite | rojo visto | — | — |
| S8a | servidor | Objeto en `track_row.py` (pista y álbum): cadena en la consulta, firma y `last_accessed_at` en lote | S7 | `interfaces/http/track_row.py`, `media/artwork_refs.py` | cadena → objeto → firma → acceso | unitarias + arquitectura verdes | **Sí** (firma por fila) | — |
| S8b | servidor | Objeto en `catalog.py`, búsqueda local, `library.py` y `recently_played` | S8a | esas rutas | catálogo → búsqueda → biblioteca | ídem | — | — |
| S9a | servidor | Externos: búsqueda y páginas, con `upsert` al traducir | S1b, S8b | `routes/search.py`, `routes/external_pages.py` | búsqueda → álbum → artista | ídem | — | — |
| S9b | servidor | Biblioteca externa (`artwork_id` al seguir y guardar), `display_snapshot.artwork_id`, filas de `/me/downloads` y delta del *hub* sin URL | S9a | `routes/external_library.py`, `routes/downloads.py`, `routes/bulk_downloads.py`, *hub* | biblioteca → snapshot → *hub* | ídem | — | — |
| S-bf | servidor | `ImageRef` en la materialización; resolución perezosa del catálogo existente | S9b | materialización, `media/artwork_backfill.py` | identificadores → materialización → bucle | ídem | — | — |
| S10 | servidor | Espera acotada ([DA-2]) | S9b | `media/artwork_wait.py`, las rutas de §2.3 | presupuesto → reparto → sin cancelar | ídem | — | — |
| T3a | test-verifier | §5 T3a | S10 | `tests/integration/test_artwork_wait.py` | tope → segundo plano | rojo visto | — | — |
| S11a | servidor | Canal `melora_artwork` y escucha que relee; **antes, medir** cuántos procesos tiene la API | T3a | `realtime/listener.py`, `media/artwork_ingest.py` | medición → `NOTIFY` → relectura | unitarias verdes | — | — |
| S11b | servidor | Registro de interés por sesión, entrega por stream, firma en el stream y lotes de 50 | S11a | `realtime/hub.py`, `media/artwork_interest.py` | registro → entrega → lotes | ídem | **Sí** | — |
| T3b | test-verifier | §5 T3b | S11b | `tests/integration/test_artwork_events.py` | sesión → dos usuarios → firma | rojo visto | — | — |
| S12 | servidor | Bucle `artwork-janitor`: promoción, desalojo con comprobación en la sentencia y presupuesto | S9b, S5a | `media/artwork_janitor.py`, `app.py` | promoción → desalojo → presupuesto | unitarias verdes | **Sí** (borrado correcto y privacidad) | — |
| T4 | test-verifier | §5 T4 | S12 | `tests/integration/test_artwork_janitor.py` | desalojo → promoción heredada → externos | rojo visto | — | — |
| C1a | cliente | Modelo `Artwork`, `tryParse` y perfiles del *handshake* (comprobar que es tolerante) | A1 | `lib/domain/artwork.dart`, *handshake* | modelo → *handshake* | `flutter analyze` limpio y pruebas verdes | — | — |
| C1b | cliente | Parsers de los ficheros de §3.1; comprobar `downloads_responses.dart:146` | C1a | `lib/data/api/*` | catálogo → biblioteca → externos → descargas | ídem | — | — |
| C2 | cliente | `ArtworkStore` (sin `inherited`) y renovación de tickets | C1b | `lib/state/artwork_store.dart` | fusión → renovación | ídem | — | — |
| C3 | cliente | `ImageProvider` y caché por `(artwork_id, perfil)` | C2 | `lib/ui/artwork_provider.dart` | clave → disco | ídem | — | **A2b** |
| C4 | cliente | BlurHash: decodificar y guardar en memoria | C1a | `lib/ui/blurhash_image.dart` | decodificar → memoria | ídem | — | **A2b** |
| C5 | cliente | `ArtworkImage`: estados, fundido, movimiento reducido y elección de perfil | C3, C4 | `lib/ui/artwork_image.dart` | estados → perfil → fundido → movimiento reducido | ídem | — | — |
| C6 | cliente | Brillo propio con `ShimmerScope` | C5 | `lib/ui/artwork_shimmer.dart` | reloj → banda → paradas → RTL | ídem | — | — |
| C7 | cliente | `artwork.changed`, respaldo por *fetch-through* y `429` | C2 (contrato de §2.5) | `realtime_events.dart`, almacén | evento → respaldo → `429` | ídem | — | — |
| C8 | cliente | Tope del reproductor en tableta (§3.7) | — | `player_screen.dart` | tope | ídem | — | — |
| C-IT | test-verifier | §5 C-IT | C5, C6, C7 | `test/` del cliente | estados → brillo → caché | rojo visto | — | — |
| D1 | docs | §7 al cierre | S12, C-IT | ADR-0004, README, `overview.md` | — | — | — | — |

**Orden:**
- **Servidor:** A1 → S1a → S1b → S2 → S3 → (A2a) → S-ops → S4a → S4b → S5a → T1 → S6 → S7 → T2 → S8a →
  S8b → S9a → S9b → S-bf → S10 → T3a → S11a → S11b → T3b → S12 → T4.
- **Cliente, en paralelo:** C8 (ya) · C1a → C1b → C2 → C7 · (A2b) → C4 → C3 → C5 → C6 → C-IT.
- **A2a y A2b** se solapan con todo.
- **S6** no depende de nada y puede adelantarse en la fila del servidor, pero nunca va a la vez que otra
  pieza de servidor.
- **Nada bloquea A1:** puede empezar ya.

Después:
1. `code-reviewer` y `security-auditor` revisan el diff completo; el auditor, con la lista de piezas
   **Seg**.
2. Se cierran sus hallazgos.
3. Se reconstruye la imagen de `api` y `worker`.
4. Sólo entonces se entrega el paquete del owner (`milestone-gates.md`).

---

## 9. Trazabilidad

| Decisión | Pieza(s) | Dónde |
|---|---|---|
| D-245: BlurHash sacado de la miniatura y guardado | S4a, S4b, C4, C5 | §1.4, §1.5 |
| D-245: caché por portada y perfil, no por URL | C3 | §3.3 |
| D-246.1: opción c | S10, S11a, S11b, C7 | §1.9, §1.10, [DA-2] |
| D-246.2: temporal salvo referencia; la fila y el BlurHash, para siempre | S12 | §1.11, [DA-3], [DA-4] |
| D-246.3: BlurHash quieto a los 5 s o si falla | C5, C6 | §3.5, §3.6 |
| D-246.4: excepción con movimiento reducido | A1, C5, C6 | §4 |
| D-247.1: original a 1280, sin ampliar | S5a, S7 | §1.5, §1.7 |
| D-247.2: escalera P1-P5 | S7, C5 | §2.4, §3.5 |
| D-247.3: tope en tableta | C8 | §3.7 |
| D-247.4: artistas con `-p` y el mismo perfil | S1a, S5a | §1.1, §1.5 |
| D-247.5: mosaicos en P1-P4 | M28 | [DA-6] |

---

## 10. Borrador del paquete de prueba del owner (sólo escenarios)

Contra el servidor real, con la imagen de `api` y `worker` reconstruida, en el emulador de móvil y en
escritorio.

- **E1, portadas en todas partes.** Recorre Home, la búsqueda (pistas, álbumes y artistas), una página
  de álbum, una de artista, la biblioteca (álbumes guardados y artistas seguidos), Downloads, el
  reproductor, el miniplayer, la barra de reproducción y la cola.
  **Ves:** la portada real en todos los sitios; los artistas en círculo y sin deformar; las playlists,
  todavía con iniciales (los mosaicos son M28).
- **E2, la primera vez.** Busca un artista que nunca hayas buscado.
  **Ves:** la lista sale con un difuminado del color de cada portada, casi a la vez que el texto, y
  después las portadas aparecen encima con un fundido corto. Las iniciales casi no se ven.
- **E3, servidor lento.** Con el retraso de prueba de S5a puesto (sólo en desarrollo).
  **Ves:** el difuminado y, al rato, una línea brillante que lo recorre. Se para a los 5 s como mucho y
  el difuminado se queda quieto. Al quitar el retraso, las portadas aparecen solas, sin tocar nada.
- **E4, volver a una portada.** Sal de la página y vuelve; luego cierra la app y ábrela.
  **Ves:** las portadas salen al instante, sin difuminado ni brillo.
- **E5, tableta y horizontal.** Emulador de tableta, en vertical y en horizontal.
  **Ves:** la portada del reproductor no ocupa todo el ancho y sigue nítida.
- **E6, movimiento reducido.** Activa «quitar animaciones» en Android y en Windows.
  **Ves:** el difuminado quieto, sin brillo, y la portada en seco, sin fundido.
- **E7, sin canal.** Con una lista abierta, para la API un momento y vuelve a arrancarla.
  **Ves:** las portadas que faltaban llegan igualmente.
- **E8, dos cuentas.** Abre las mismas páginas con otra cuenta.
  **Ves:** lo mismo, y la segunda vez sale al instante.
- **Lo que el owner no puede probar** (sólo integración, en T4 y T2): la caducidad de 7 días y la
  renovación del ticket a las 24 h. Ver la pregunta O3.

---

## 11. Fuera de M27

- Mosaicos de playlists y mixes (M28, [DA-6]) y portada subida de playlist (D-10).
- Precalentamiento masivo en importaciones y en «Download all» (ADR-0007, «Qué queda abierto», punto 8).
- Administración: estadísticas, forzar la limpieza y reintentar las fallidas.
- AVIF.
- El reproductor a un lado en tableta, al estilo de Spotify (D-247.3, mejora futura).
- La reconciliación `missing` completa (§8.5). El *fetch-through* ya trata `missing` como `pending`.

---

## Preguntas para el owner

Ninguna bloquea piezas.

- **O1.** ¿Los mosaicos son **M28** y van justo después de M27, o va antes M16? Recomendación: M28
  después de M16, porque mientras tanto las playlists se ven bien con las iniciales.
- **O2.** ¿El brillo va **sin tiempo mínimo visible**? Es la opción (a) de la investigación §6.3, que no
  estaba entre las cuatro de D-246: la portada aparece en cuanto llega, aunque corte la línea a mitad de
  pasada. Es lo que se implementa salvo que elijas (b), con 400 ms mínimos.
- **O3.** La caducidad de 7 días y el ticket de 24 h sólo se prueban en integración. ¿Te vale así, o
  quieres un ajuste de desarrollo que los acorte para verlos tú en el paquete?
