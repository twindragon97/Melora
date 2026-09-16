# ADR-0007: Sistema de artwork

- Status: Accepted
- Date: 2026-09-12
- **Revisión cruzada 2026-09-12 (d) — invalidación de mosaicos (punto 10 del cierre del Architecture Gate):** se audita la afirmación central del §6 ("la invalidación es la propia clave") contra cinco casos difíciles: playlist reordenada, pista que **gana** artwork más tarde, artwork **sustituido**, **mix regenerado** sin acción del usuario (D-13) y playlist con **menos de cuatro** portadas que luego alcanza cuatro. **Resultado: el principio se sostiene, pero faltaba la mitad operativa.** La clave determinista garantiza que *nunca se sirven bytes equivocados bajo una clave*; **no** garantizaba por sí sola que el **dueño** (playlist o mix) dejara de apuntar a la clave vieja, porque tres de los cinco casos cambian la composición **sin tocar el dueño**. Se añade el **§6.1** (quién recalcula, cuándo, con qué coalescencia y qué ocurre con el mosaico anterior), se precisa la fórmula del §6 con `tile_count` y separadores, se fija la **inmutabilidad de contenido** de una fila `artwork` como invariante de la que depende todo lo demás, se persiste `mosaic_components` para que el §8.5 pueda regenerar de verdad y se refuerza la condición **"solo mientras"** de D-79 en el §8.6. Secciones afectadas: §1, §6, **§6.1 (nueva)**, §7, §8.3, §8.5, §8.6, §9, "Consequences", "Qué queda abierto" y "Validation".
- **Revisión cruzada 2026-09-12 (c) — D-82 (modelo común de TrackList):** se revisa el punto 16 de D-82 ("las iniciales son placeholder y fallback, nunca diseño") y su corolario ("una fila de lista con pista no descargada puede tener artwork igualmente"). **Resultado: ya cubierto, sin cambios de diseño.** El fallback de iniciales está fijado en **§5** (cadena `Track → Album → Artist → null`; solo cuando el resultado es `null` el cliente usa iniciales, que D-41 define como fallback y no como diseño) y los casos "está cargando" y "falló la carga" están cubiertos por el `state` de **§9** (`available | pending | unavailable`) y por **§10** (fetch-through con tope de 3 s ⇒ `404` con `Retry-After` y el cliente mantiene las iniciales; `failed` y `permanently_unavailable` caen por la cadena del §5). La independencia entre artwork y audio está en **Context 1** y **§10.5** (D-38/D-44: "metadatos sí, artwork sí, audio no" es un estado normal). Única adición, aclaratoria y no nueva: un bullet en **§5** que dice explícitamente que la cadena de artwork **no depende del estado de descarga de la fila**. Secciones afectadas: §5 (un bullet) y "Decisiones vinculantes".
- **Revisión 2026-09-12 (b):** incorpora **D-78** y **D-79**. D-78 **sustituye** la propuesta de este ADR de un tamaño canónico de **1000 px "pendiente de confirmar"**: la cifra **no se fija todavía** y pasa a ser **parámetro de implementación** que se decidirá tras estudiar las necesidades reales de móvil, escritorio, reproductor grande, página de álbum y mosaico, evitando almacenar imágenes absurdamente grandes del proveedor. Lo que se conserva es el **modelo**: asset original o de referencia + derivados normalizados cacheables. D-79 **cierra la pregunta abierta sobre backups**: el artwork **persistente sí** entra; la caché temporal o de búsqueda, los derivados redimensionables y los mosaicos regenerables **no**. Secciones afectadas: §2, §4, §8 (nuevo §8.6), §9, "Consequences", "Qué queda abierto" y "Validation".
- **Revisión 2026-09-12:** incorpora **D-59**. El owner **confirma** el TTL temporal de 7 días y la gracia de huérfanos de 30 días, y **sustituye el presupuesto fijo de 5 GB** por un presupuesto **sin cifra universal, configurable por el administrador**. Reafirma que el artwork persistente **no caduca mientras tenga referencias** y que la limpieza es *reference-aware* más LRU o last-accessed, sin borrar nunca una imagen referenciada por Track, Album, Playlist o Mix. Secciones afectadas: §7, §8 y "Qué queda abierto".
- Cierra: **D-41** en sus residuos explícitos (TTL, límites de almacenamiento, limpieza y promoción de caché temporal a persistente) y la mecánica de mosaicos, invalidación, endpoints y autorización. Con D-79, cierra también la política de copias de seguridad del artwork.
- Decisiones vinculantes que lo condicionan: **D-41** (decisión transversal de artwork), **D-08** (discografía completa: se conocen pistas sin audio), **D-10** (portada de playlist automática por mosaico; portadas personalizadas fuera de v1), **D-13** (mosaico por defecto de todos los mixes; **los mixes se regeneran solos, sin acción del usuario**), **D-23/D-25** (nada público salvo la lista cerrada de endpoints), **D-32** (YouTube Music como fuente de metadatos), **D-37** (no afirmar lo que no es cierto), **D-38/D-44** (estado normal "metadatos sí, artwork sí, audio no"), **D-46/D-47** (el artwork de una playlist privada no puede revelar actividad ajena), **D-59** (TTL, gracia y presupuesto configurable), **D-78** (sin tamaño canónico fijado; modelo original + derivados), **D-79** (qué entra en los backups; los mosaicos quedan fuera **solo mientras** sean reconstruibles desde contenido persistente), **D-82** (las iniciales son placeholder y fallback, nunca diseño; el artwork de una fila es independiente del estado de descarga).
- Depende de: ADR-0001 (`Artwork` como entidad compartida y cuarto nivel de deduplicación), ADR-0002 (§2.1: el proveedor devuelve **referencias**, el fetch lo hace siempre el servidor; sin SSRF), ADR-0003 (módulo 4 Media; el worker genera derivados), ADR-0004 (§3 layout direccionado por contenido, §4 política de caché, **§8 copias de seguridad**), ADR-0006 (§9 tickets de media), ADR-0009 (eventos de entidad que hacen que el cliente refresque la referencia de artwork, §6.1), ADR-0014 (§8.2 publicación atómica de un mix: es la transacción en la que se recalcula la clave de su mosaico).
- Evidencia externa: `docs/specifications/integrations/youtube-music.md` §2 (las miniaturas traen `{url, width, height}` y **el sufijo de tamaño de la URL es reescribible**).
- **Nota de numeración:** ADR-0003 §12 anticipaba "ADR-0007" para el transporte de tiempo real. El owner ha fijado que este número corresponde al artwork; contrato de API y tiempo real se numerarán a partir de ADR-0008.

## Context

D-41 es transversal: sin artwork, la búsqueda, el catálogo, la biblioteca, las playlists, los mixes y el reproductor se ven rotos, y el prototipo lo disimula con un bloque de dos iniciales que **no es una decisión de diseño** sino una limitación de la herramienta.

Tres exigencias del owner delimitan el problema:

1. **El artwork es independiente del audio.** Es válido y esperado tener metadatos y portada sin fichero de audio (D-38, D-44).
2. **Lo sirve MeloraServer.** Una vez cacheada, el cliente pide la imagen a Melora, nunca a YouTube Music; así las peticiones repetidas contra la fuente bajan con el tiempo.
3. **Las respuestas JSON llevan URL o referencia, nunca bytes.**

A esto se suma una restricción heredada: D-25 obliga a autenticar también las imágenes, porque una URL de portada accesible sin sesión revela el catálogo. Y una lección de la auditoría: Downtify descarga la portada haciendo un `GET` a una URL **enviada por el cliente** (`_download_cover`), con riesgo de SSRF documentado. Melora no reproduce ese patrón (ADR-0002 §2.1).

## Options considered

1. **Proxy en vivo a la fuente en cada petición.** Rechazada: convierte cada scroll en tráfico contra YouTube Music, contradice D-41, y ata la UI a la disponibilidad de un tercero.
2. **Guardar los bytes en PostgreSQL.** Rechazada por ADR-0004 §3 (los medios no viven en la base de datos).
3. **Una copia de la imagen por pista.** Rechazada explícitamente por D-41: un álbum de 20 pistas guardaría 20 veces la misma portada.
4. **Dejar que el cliente genere los mosaicos.** Rechazada por D-41 ("lo genera, cachea, invalida y sirve MeloraServer") y porque N clientes recomponiendo la misma imagen es trabajo repetido y resultados divergentes.
5. **Elegida:** entidad `Artwork` compartida, deduplicada por URL de origen y por hash de contenido, almacenada en el layout direccionado por contenido de ADR-0004, con derivados por tamaño regenerables, mosaicos deterministas por clave de composición, y servicio autenticado con los tickets de ADR-0006 §9.

## Decision

### 1. Modelo de datos

`artwork` (amplía los campos ya fijados por D-41 y ADR-0001 §2):

`id` · `content_hash` (SHA-256 de los bytes originales, **único**) · `mime_type` · `width` · `height` · `byte_size` · `kind` (`cover` | `artist` | `generated_mosaic`) · `persistence` (`temporary_ttl` | `persistent`) · `state` (`pending` | `available` | `failed` | `missing` | `permanently_unavailable`) · `local_storage_reference` · `mosaic_components` (**nuevo**, nullable; solo para `kind = generated_mosaic`: lista **ordenada** de los `content_hash` de sus 0–4 componentes, §6.1) · `first_seen_at` · `last_accessed_at` · `expires_at` (nullable) · `fetch_attempts`.

`artwork_source` (tabla aparte, porque una misma imagen llega por varias URLs):
`artwork_id` · `provider` · `source_url_canonical` (**único por proveedor**) · `fetched_at` · `last_verified_at` · `http_etag` · `state` · `ingest_profile_version` (§2).

Referencias: `Track.artwork_id`, `Album.artwork_id`, `Artist.artwork_id`, `Playlist.artwork_id` (nullable). **Nunca una copia por pista** (D-41): las pistas de un álbum apuntan a la misma fila.

**Doble deduplicación, como manda ADR-0001 §8 nivel 4:**
- *Antes* de descargar: por `(provider, source_url_canonical)` ⇒ si ya la conocemos, no se sale a la red. **No depende de ningún tamaño.**
- *Después* de descargar: por `content_hash` ⇒ dos URLs distintas con los mismos bytes colapsan en **una** fila y **un** fichero; la segunda URL se añade como `artwork_source` del mismo `artwork`. **Solo converge entre descargas hechas con el mismo perfil de ingesta** (§2).

**Invariante de inmutabilidad de contenido (explícita desde la revisión (d)).** Una fila `artwork` **nunca cambia de bytes**. `content_hash` es su identidad, no un atributo mutable: "sustituir la portada de una pista" significa **siempre** repuntar `Track.artwork_id` a otra fila (o crear una nueva), jamás reescribir el fichero bajo la misma fila. Esta invariante es la que sostiene el §6: si los bytes pudieran cambiar bajo una misma identidad, una clave de mosaico podría quedar obsoleta **sin cambiar**, y ninguna estrategia de invalidación lo detectaría. Consecuencias: `immutable` en la caché HTTP del §9 es cierto; el caso 3 del §6.1 es un cambio de referencia y no un evento de escritura; y el colapso por `content_hash` de una fila `pending` publicada al cliente **no puede borrar el `id` antiguo**: se conserva como alias hacia la fila superviviente para que un cliente con el `id` viejo no reciba `404`.

### 2. Normalización de la URL de origen y perfil de ingesta (D-78)

YouTube Music entrega `thumbnails: [{url, width, height}]` y **el sufijo de tamaño de la URL es reescribible** (`youtube-music.md` §2). Si cada pantalla pidiera el tamaño que le conviene, la misma portada produciría N ficheros con N hashes distintos y la deduplicación por contenido no deduplicaría nada.

**Regla estructural, que se mantiene:** la instancia pide **siempre un único tamaño de referencia por proveedor** —el *perfil de ingesta*—, reescribiendo el sufijo antes de descargar, y guarda **esos** bytes como `original`. Todos los tamaños que consume la UI son **derivados locales** (§4). Esto es lo que hace efectiva la deduplicación por hash.

**Lo que D-78 cambia: la cifra.** La revisión anterior proponía **1000 px como valor de arranque pendiente de confirmación**. El owner **no lo confirma y no fija ninguna cifra todavía**. En su lugar:

- El perfil de ingesta es **un parámetro de configuración de la instancia sin valor por defecto aprobado**. La arquitectura queda igual; el número se decide en implementación.
- **Cómo se decidirá**, en este orden: (1) inventariar los tamaños **realmente** necesarios en los diseños —lista y grid de móvil, escritorio, **reproductor grande**, **página de álbum** y **celda de mosaico**—; (2) fijar con ellos la escalera de derivados (§4); (3) elegir el perfil de ingesta como **el tamaño más pequeño que cubra el derivado mayor** sin recortarlo, más el margen mínimo que exija el redimensionado.
- **Se evita explícitamente almacenar imágenes absurdamente grandes** del proveedor cuando no aportan nada a ninguna pantalla. Los topes duros del §3 (2 MB, 2000 × 2000) siguen siendo el techo absoluto, no el objetivo.
- El perfil elegido se registra como `ingest_profile_version` en `artwork_source`, igual que `artwork_url_normalizer_version`, de modo que siempre se sabe con qué criterio se bajó cada fichero.

**Qué implica esto para la deduplicación por hash**, que dependía de un tamaño canónico único:

1. **Dentro de una instancia con un perfil estable, la deduplicación funciona exactamente igual.** Es la propiedad que de verdad importa: un álbum de 20 pistas sigue ocupando una portada.
2. **Se pierde la convergencia garantizada entre instancias distintas.** Dos servidores con perfiles diferentes obtendrán hashes diferentes para la misma portada. **No era un requisito**: no hay federación, ni pool compartida entre instancias, ni deduplicación cruzada en los backups.
3. **Cambiar el perfil no invalida nada ni obliga a volver a descargar.** Crea, como mucho, una **segunda generación de hashes** para imágenes vistas de nuevo: dos filas `artwork` para la misma imagen lógica, cada una con sus derivados. Es un duplicado **tolerado y acotado**, no un error, y la capa de deduplicación *pre-descarga* por `(provider, source_url_canonical)` evita que se dispare, porque una URL ya conocida no se vuelve a bajar.
4. **El `content_hash` sigue siendo la identidad del fichero**, el nombre del directorio y el `ETag` (§9). Nada de eso depende de cuál sea la cifra, solo de que los bytes sean los que son.
5. **Los mosaicos heredan la consecuencia:** `mosaic_key` se calcula con los hashes de las portadas componentes (§6), así que cambiar el perfil cambia las claves de los mosaicos afectados y provoca su regeneración. Es barato y seguro: el mosaico es un derivado regenerable, no un dato (§8.6). El camino por el que esa regeneración llega al dueño es el del **§6.1, disparador E**.
6. **Mientras el perfil no esté decidido no se puede afirmar** que la deduplicación por hash sea "estable para siempre". Lo honesto (D-37) es decir que es estable **por instancia y por generación de perfil**, y dejarlo escrito aquí en vez de descubrirlo al medir.

La normalización descarta además parámetros de consulta volátiles y se versiona (`artwork_url_normalizer_version`), igual que el normalizador de ADR-0001 §4.

### 3. Ingesta: el servidor y solo el servidor (anti-SSRF)

Reglas de obtención, aplicadas en el módulo Media:

1. La URL procede **siempre** de una respuesta de `MusicCatalogProvider` ya normalizada (ADR-0002 §2.1). **Jamás** de un cuerpo de petición del cliente. Este es exactamente el fallo de Downtify que no se reproduce.
2. Solo `https`, solo hacia hosts de una **lista de permitidos** por proveedor.
3. Resolución de DNS comprobada: se rechazan direcciones de bucle local, privadas, enlace local, ULA y metadatos de nube. Los redirects se siguen con el mismo control en cada salto, con un máximo de 3.
4. Límites: `timeout` de conexión y de lectura, tamaño máximo 2 MB, dimensiones máximas 2000 × 2000, `Content-Type` que debe ser `image/*` **y** confirmarse al decodificar (defensa frente a bombas de descompresión y a ficheros disfrazados). Estos son **topes de seguridad**, no el perfil de ingesta del §2.
5. Los metadatos EXIF no se propagan a los derivados.
6. Concurrencia acotada y *pacing* por proveedor compartido entre usuarios (ADR-0002 §5.7), igual que el resto de llamadas salientes.
7. Se escribe primero en temporal y se publica con `rename` al layout definitivo, como el audio (ADR-0004 §3).

### 4. Derivados y layout

Se reutiliza el layout ya decidido en ADR-0004 §3:

```
/data/media/artwork/<hash[0:2]>/<hash>/original.<ext>
/data/media/artwork/<hash[0:2]>/<hash>/<size>.webp
/data/media/generated/mosaic/<mosaic_key>.webp
```

- **Escalera fija de tamaños, con valores pendientes (D-78).** La regla se mantiene: el conjunto de tamaños servidos es **cerrado, pequeño y conocido**, un tamaño que no esté en la escalera se sirve con el inmediato superior, y **no se generan tamaños arbitrarios a petición**. Los **valores concretos** salen del estudio de diseños descrito en §2 y son parámetro de implementación. La escalera que se venía usando como ejemplo de trabajo —64, 160, 320, 640, 1000 px de lado mayor— **queda como ilustración, no como decisión**.
- El contrato expone estos tamaños como **perfiles** (ADR-0011 §7): el cliente usa los que el servidor publica y no codifica cifras propias.
- **Formato de derivado: WebP**, decodificable por Flutter en Android y Windows y claramente más pequeño que JPEG a igual calidad. El `original` se guarda tal y como llegó.
- **Generación perezosa**: el primer `GET` de un tamaño lo genera (operación de milisegundos) y lo guarda. Las cargas masivas —importaciones, sincronización de loved tracks— las precalienta el worker.
- **Los derivados son desechables**: borrar cualquier `<size>.webp` es siempre seguro; se regenera. Solo el `original` es dato. Esta propiedad es la que hace posible la regla de backups de §8.6.

### 5. Artwork de álbum, de pista y de artista: cadena de resolución en el servidor

Una pista puede no tener portada propia y heredar la del álbum. Esa cadena la resuelve **el servidor**, no el cliente, para que todas las pantallas se comporten igual:

`Track.artwork` → `Album.artwork` → `Artist.artwork` → `null`.

La API devuelve la referencia ya resuelta más un campo `inherited` (`none` | `album` | `artist`) por si la UI quiere distinguirlo. Cuando el resultado es `null`, el cliente usa el **fallback de iniciales**, que D-41 define como fallback y no como diseño.

Un remaster o una reedición son `Album` distintos (ADR-0001 §2) y por tanto pueden tener portada distinta sin ningún caso especial.

- **La cadena no depende del estado de descarga de la fila (D-82, aclaración 2026-09-12).** El artwork de un `TrackListItem` (ADR-0011 §10) se resuelve igual sea cual sea su `availability`: una pista `not_available`, `queued`, `downloading`, `needs_pick` o `failed` tiene exactamente el mismo artwork que tendría estando `available`. Es la lectura literal de "metadatos sí, artwork sí, audio no" (D-38, D-44, §10.5) aplicada a una fila de lista: **el audio y la imagen son ciclos de vida independientes**. Las iniciales aparecen únicamente cuando la cadena termina en `null`, cuando el `artwork.state` es `pending` (imagen aún no obtenida, §10) o cuando la carga falla; **nunca** por el hecho de que la pista no esté descargada.
- **La cadena es también la entrada del mosaico.** La "portada de una pista" que compone un mosaico (§6) es el resultado de esta cadena, no `Track.artwork_id` en crudo. Por tanto, un cambio en la portada del **álbum** o del **artista** puede cambiar la composición de un mosaico sin que ninguna pista cambie, y entra por el disparador B del §6.1 igual que un cambio en la pista.

### 6. Mosaicos de playlists y mixes (D-10, D-13, D-41)

**Clave determinista**:

```
mosaic_key = sha256( layout_version ‖ kind ‖ tile_count ‖ h_1 ‖ … ‖ h_tile_count )
```

- `tile_count ∈ {0,1,2,3,4}` y los `h_i` son `content_hash` de longitud fija. **`tile_count` va dentro del hash y los campos son de longitud fija o llevan separador**: sin eso, la concatenación de 3 hashes y la de 4 podrían, en teoría, construirse de forma ambigua, y el caso 5 del §6.1 —pasar de 3 a 4 portadas— es exactamente el que lo provocaría. La precisión no cambia el diseño; lo hace correcto.
- 4 portadas ⇒ mosaico 2×2 · 3 o 2 ⇒ composición adaptada · 1 ⇒ portada única · 0 ⇒ artwork genérico de Melora (D-41 literal). **El caso 0 no es "sin clave"**: `tile_count = 0` produce una clave constante por `(layout_version, kind)`, compartida por todas las listas vacías de portada. Así "no tener portadas" es un estado con clave, y pasar de 0 a 1 es un cambio de clave ordinario, no un caso especial.
- "Válida" significa que la **cadena del §5** termina en un `artwork` con `state = available`; una pista sin portada **no** deja un hueco: se salta y entra la siguiente.
- **Ventana de exploración acotada**: las portadas se buscan entre los primeros `mosaic_scan_limit` ítems de la lista (valor de arranque **50**, configuración de servidor). Si en esa ventana no hay cuatro válidas, se compone con las que haya. Sin este tope, una playlist de 5 000 pistas sin portadas obligaría a recorrerla entera cada vez que se recalcula la clave. El tope forma parte de la definición de la composición y por tanto es **determinista**: dos servidores con la misma lista y el mismo tope calculan la misma clave.
- El resultado se almacena en `/data/media/generated/mosaic/<mosaic_key>.webp` y se registra como un `artwork` de `kind = generated_mosaic` **con sus `mosaic_components`** (§1), de modo que la misma composición en dos playlists distintas comparte un único fichero. La `Playlist` y el `Mix` guardan `mosaic_key_current`.
- **La invalidación es la propia clave**: al cambiar la composición cambia la clave, así que **jamás se sirven bytes obsoletos bajo una clave** y no hace falta purgar cachés. Lo que la clave **no** hace por sí sola es actualizar el puntero `mosaic_key_current` del dueño: eso es el §6.1, y sin él tres de los cinco casos auditados dejarían un mosaico obsoleto perfectamente servible.
- `layout_version` permite rediseñar el mosaico en el futuro invalidando todo de golpe, sin migración.
- Es el comportamiento por defecto de **todos** los mixes generados (D-13). Las portadas personalizadas quedan fuera de v1 (D-10), pero el modelo ya las admite: bastaría con que `Playlist.artwork_id` apunte a un `artwork` subido, en cuyo caso el mosaico deja de calcularse para esa lista.

**Privacidad**: el nombre del fichero es un hash, pero el mosaico de una playlist privada revela su composición, así que se sirve con la misma autorización que el resto (§9). Nada de mosaicos públicos (D-46, D-47).

#### 6.1 Ciclo de vida de la clave: quién recalcula, cuándo, y qué pasa con el mosaico anterior

La clave determinista resuelve la mitad del problema —que una clave nunca signifique dos imágenes distintas— y deja la otra mitad sin dueño: **quién se entera de que la composición ha cambiado**. Tres de los cinco casos auditados cambian la composición **sin que nadie toque la playlist ni el mix**, así que "la clave es la invalidación" solo es cierto si existe el mecanismo que sigue.

**Regla base, la que hace innecesario confiar en los disparadores:** `mosaic_key_current` es la **caché de un valor derivado, nunca la verdad**. La verdad es la composición actual. Toda respuesta que incluya el artwork de una playlist o de un mix se sirve con la clave **de la composición vigente**; si el valor cacheado diverge, se recalcula, se corrige y se sirve el correcto. Los disparadores de abajo existen para que esa validación acierte casi siempre y no para que el sistema dependa de ellos: **un disparador perdido produce como mucho una recomputación tardía, nunca una imagen equivocada permanente.**

**Coste de recalcular**, que es lo que permite tratarlo así: leer el `artwork_id` resuelto y su `state` de como mucho `mosaic_scan_limit` ítems ya indexados y hashear ≤4 valores. Es una consulta indexada, sin red y sin imagen. **Generar** el mosaico, que sí cuesta, sigue siendo perezoso: solo ocurre en la primera petición de bytes de esa clave (§4). Una clave que nunca se pide nunca produce un fichero.

**Disparadores de recomputación:**

| | Disparador | Quién lo ejecuta | Cuándo |
|---|---|---|---|
| A | Mutación del dueño: añadir, quitar o **reordenar** ítems (D-10); crear la lista; "Guardar como playlist" (ADR-0014 §11) | módulo Library | **En la misma transacción** que la mutación, de forma síncrona |
| B | Cambio de la portada resuelta de un ítem dentro de la ventana: `artwork.state` pasa a `available` (o a `permanently_unavailable`), o se repunta `Track/Album/Artist.artwork_id` (§5) | módulo Media emite la invalidación; el worker la aplica | **Asíncrono y coalescido** (ver abajo) |
| C | Publicación de un mix regenerado (D-13, ADR-0014 §8.2) | módulo Personalization | **En la misma transacción** que la publicación atómica |
| D | Borrado del dueño o sustitución por una portada subida | Library / Personalization | En la misma transacción |
| E | Cambio de `layout_version` o del perfil de ingesta (§2, consecuencia 5) | administración | **Implícito**: la clave cambia por construcción; se corrige al leer o en la pasada de reconciliación, sin migración |

**Coalescencia del disparador B, que es el único peligroso por volumen.** Una importación o un precalentamiento pueden pasar cientos de portadas a `available` en pocos segundos, y cada una puede tocar varias listas. Reglas:

1. La invalidación se resuelve con el índice inverso ya existente por `track_id` sobre `playlist_item` y `mix_item`, restringido a `position < mosaic_scan_limit`. Un ítem fuera de la ventana **no invalida nada**, que es la mitad del ahorro.
2. Las invalidaciones se **agrupan por dueño** y se aplican con un retardo `mosaic_invalidation_debounce` (valor de arranque **60 s**, configuración). 500 portadas que llegan juntas producen **una** recomputación por lista afectada, no 500.
3. Se ejecutan en el worker, **nunca en la ruta de petición**, y con el mismo reparto equitativo por usuario del resto del trabajo de fondo (ADR-0005 §5), para que la importación de un usuario no retrase la de otro.

**Qué ocurre con el mosaico anterior**, en todos los casos y sin excepción:

- **No se sobrescribe nunca.** El fichero viejo sigue siendo el contenido correcto de su clave vieja; el nuevo se escribe bajo otro nombre. Es la invariante del §1 aplicada al mosaico.
- Pierde su referencia y entra en la limpieza del **§8.3**: se borra a los 7 días si no es la clave vigente de ninguna lista.
- **Esa gracia de 7 días es deliberada, no inercia**: un cliente que tenga en memoria una respuesta anterior sigue recibiendo una imagen válida en lugar de un `404` mientras refresca. Se documenta aquí para que nadie la "optimice" a borrado inmediato.
- **La frescura en el cliente viene del payload de la entidad, no del fichero.** Los bytes se sirven con `immutable` (§9) porque la relación clave→bytes es permanente; la **referencia** que contiene la clave viaja en el JSON de la playlist o del mix, que no es cacheable a largo plazo, y su cambio se anuncia con el evento de entidad correspondiente (ADR-0009; para mixes, `personalization.invalidated`). Un cliente que no refresque el JSON verá la imagen anterior hasta que lo haga: es *desactualización del cliente*, acotada y visible, no un mosaico obsoleto servido por el servidor.

**Los cinco casos auditados, resueltos:**

| # | Caso | Qué cambia | Disparador | ¿Queda un mosaico obsoleto servible? |
|---|---|---|---|---|
| 1 | Playlist **reordenada** de modo que cambian sus cuatro primeras portadas válidas | el orden de la composición ⇒ otro `join` de hashes ⇒ otra clave | **A**, síncrono en la transacción de reordenación | No. El puntero se actualiza antes de confirmar la mutación |
| 2 | Una de las cuatro primeras **gana artwork** (`pending` → `available`) | una pista que se saltaba entra en la composición y desplaza a la que ocupaba el cuarto hueco | **B**, coalescido | No, tras el debounce. **Antes** del cambio el mosaico que salta la pista sin portada era *correcto*, no obsoleto: la definición de "válida" del §6 lo hace legítimo |
| 3 | El artwork de una de las cuatro **se sustituye** por otro (cambia el hash) | `Track/Album/Artist.artwork_id` repunta a otra fila (§1: los bytes de una fila no cambian) | **B** | No. Y como la clave se construye con **hashes** y no con `artwork_id`, es además inmune al colapso por deduplicación del §1 |
| 4 | **Mix regenerado** (D-13), cuya composición cambia sin acción del usuario | la lista de `mix_item` se sustituye por la nueva | **C**, dentro de la publicación atómica de ADR-0014 §8.2 | No. Y si la regeneración **no** publica (no alcanza `mix_min_items`), la composición no cambia y **la clave tampoco**: el mix conserva su mosaico, que es lo correcto |
| 5 | Playlist con **menos de cuatro** portadas que luego alcanza cuatro | `tile_count` pasa de 0/1/2/3 a 4 y cambia el layout | **B** (cada portada que llega es un evento B) | No. `tile_count` va dentro del hash, así que el cambio de layout cambia la clave por construcción |

**Nota sobre el caso 5 y el caso 2**: son el mismo mecanismo repetido, y por eso el debounce importa. Una lista recién importada puede recalcular su clave dos o tres veces en los primeros minutos, conforme llegan portadas. Con generación perezosa, casi siempre **solo la última clave llega a materializar un fichero**.

### 7. Persistencia, TTL y promoción (cierra los residuos de D-41)

| Situación | `persistence` | Política |
|---|---|---|
| Artwork visto en un resultado de búsqueda | `temporary_ttl` | `expires_at = last_accessed_at + 7 días` (configurable) |
| Artwork de una entidad del catálogo referenciada | `persistent` | Sin caducidad |
| Artwork de una pista con audio en la pool | `persistent` | Sin caducidad |
| Mosaico de playlist o mix | derivado regenerable | Sin caducidad mientras la clave esté vigente |

**Promoción a `persistent`** (residuo explícito de D-41): ocurre **dentro de la misma transacción** que crea la referencia, en cuanto sucede cualquiera de estas cosas:
- la `Track`, `Album` o `Artist` pasa a ser una entidad del catálogo referenciada (deja de ser un resultado efímero);
- cualquier usuario la referencia en privado: like (D-38), ítem de playlist, **ítem de un mix publicado**, álbum guardado, follow, historial, loved sincronizado (D-44);
- se adquiere un `AudioAsset` para la pista;
- **entra en un mosaico vigente**, es decir, en el momento en que se calcula una clave que la incluye (§6.1) y **en la misma transacción que esa recomputación**.

La promoción es **de un solo sentido**: nunca se degrada a temporal. Lo que deja de estar referenciado se gestiona como huérfano (§8), no como democión.

Consecuencia útil para §8.6, ahora con el "cuándo" explícito: **promover las componentes es precondición de publicar una clave, no un efecto colateral posterior**. Por tanto **toda portada que compone un mosaico vigente es `persistent`** en todo instante observable, y un mosaico siempre se puede reconstruir a partir de contenido respaldado. Esto es lo que hace cierta —y no solo deseable— la exclusión de mosaicos del backup que autoriza D-79.

### 8. Límites de almacenamiento, limpieza y copias de seguridad

Trabajo periódico del scheduler (ADR-0003 §1):

1. **Temporales caducados**: `persistence = temporary_ttl` y `expires_at < now()` ⇒ se borran fichero y derivados. La fila se conserva si aporta deduplicación futura; si tampoco eso, se borra.
2. **Huérfanos persistentes**: `artwork` sin ninguna referencia (catálogo, privada o mosaico) entra en un **periodo de gracia de 30 días** antes de borrarse. La gracia evita perder una imagen por un borrado transitorio.
3. **Mosaicos**: los que no son la clave vigente de ninguna playlist ni mix se borran a los 7 días. Esa ventana es también la que da margen a un cliente con un payload antiguo (§6.1).
4. **Presupuesto de almacenamiento** (`artwork_storage_budget`, **sin cifra universal fija: lo configura el administrador** (D-59); la instalación puede proponer un valor inicial): al superarse, se desaloja en este orden estricto:
   1. derivados de mayor tamaño menos usados (regenerables, coste cero),
   2. temporales por LRU,
   3. originales huérfanos en periodo de gracia.
   **Nunca se borra un `original` referenciado**, y una componente de un mosaico vigente es, por el §7, un original referenciado y persistente. Si tras agotar los tres pasos sigue excediéndose el presupuesto, el sistema **avisa al administrador** en lugar de destruir datos referenciados.
5. **Reconciliación**: fichero ausente para una fila `available` ⇒ `state = missing` y se intenta recuperar. Para un `artwork` obtenido de un proveedor, se vuelve a obtener desde sus `artwork_source` (§10); para un `kind = generated_mosaic`, **se regenera desde sus `mosaic_components`** (§1), sin salir a la red y sin necesidad de consultar al dueño —la clave es un hash y **no es invertible**, así que guardar la lista de componentes es lo que convierte "regenerable" en una propiedad y no en una intención—. La misma pasada revalida los `mosaic_key_current` de las listas modificadas desde la ejecución anterior, como red de seguridad del disparador B (§6.1), y **denuncia como violación de invariante** cualquier `generated_mosaic` cuyas componentes no sean todas `persistent`, porque sería un mosaico no reconstruible tras una restauración. Nunca se borra la fila: la identidad y las referencias privadas deben sobrevivir, igual que con el audio (ADR-0004 §3).

#### 8.6 Copias de seguridad (D-79) — complementa ADR-0004 §8

Cierra la pregunta que este ADR dejaba abierta. La regla se apoya en una sola distinción: **qué es irremplazable y qué es reconstruible**.

| Contenido | ¿Backup? | Por qué |
|---|---|---|
| `artwork` con `persistence = persistent`: el fichero `original` | **Sí** | Es lo único irremplazable. La fuente puede haber dejado de servir la imagen (§10.2), así que no es "re-obtenible" de forma fiable |
| Filas `artwork` y `artwork_source` (base de datos) | **Sí**, con el resto de la BD | Son identidad y referencias, no bytes. Su volumen es irrelevante y sin ellas los ficheros restaurados no significan nada |
| `artwork` con `persistence = temporary_ttl` (caché de búsqueda) | **No** | Es caché con TTL de 7 días. Restaurarla no aporta nada y solo infla el backup |
| Derivados `<size>.webp` | **No** | Regenerables desde el `original` en milisegundos (§4). Son la mayor parte de los ficheros y la menor parte del valor |
| Mosaicos `/data/media/generated/mosaic/*.webp` | **No**, **condicionado** | Regenerables de forma determinista desde sus componentes, **siempre que esas componentes sean `persistent`** — que es lo que el §7 garantiza por construcción al promoverlas en la misma transacción en que se calcula la clave |

**La condición de D-79, escrita como condición y no como supuesto.** D-79 excluye los mosaicos del backup *"si pueden reconstruirse a partir del contenido persistente"*. Esa cláusula es una **precondición verificable**, no una descripción optimista:

- **Se garantiza por delante** (§7): no existe un instante en que una clave esté publicada y alguna de sus componentes sea `temporary_ttl`.
- **Se verifica por detrás** (§8.5): la reconciliación comprueba `mosaic_components ⊆ {persistent}` y alerta si no.
- **Si alguna vez dejara de cumplirse** —por ejemplo, con portadas personalizadas subidas por el usuario, que no son re-obtenibles (residuo 3)— la exclusión **deja de ser válida para ese mosaico** y su original debería entrar en el backup como cualquier otro contenido irremplazable. La regla es "no se respalda lo reconstruible", no "no se respaldan los mosaicos".

Consecuencias operativas:

- **El layout hace la regla expresable como exclusión de rutas**, sin lógica a medida: se respalda `**/original.*` bajo `/data/media/artwork/` y se excluyen `**/<size>.webp` y todo `/data/media/generated/`. Esa es una razón más para no haber mezclado originales y derivados en el mismo nombre de fichero.
- **Tras restaurar**, la instancia arranca con originales y base de datos, y **regenera derivados y mosaicos de forma perezosa** conforme se piden (§4, §6). Como `mosaic_components` viaja en la base de datos, la regeneración no depende de recorrer las listas. El primer uso tras una restauración es algo más lento; no hay pérdida de datos ni pantallas rotas.
- **El backup no debe excluir la fila y conservar el fichero, ni al revés.** Restaurar una base de datos sin sus originales deja filas `available` sin fichero: la reconciliación (§8.5) lo detecta, marca `missing` y reintenta desde `artwork_source`; es un camino previsto, pero es degradación, no el objetivo.
- La política **no cambia** el hecho de que el audio y la clave maestra tienen sus propias reglas (ADR-0004 §8, ADR-0006 §10); el artwork solo añade su fila a esa tabla.

### 9. Endpoints y autorización (coordinado con ADR-0006 §9)

| Endpoint | Notas |
|---|---|
| `GET /media/artwork/{artwork_id}/{profile}` | Bytes. `ETag` = `content_hash + profile`. `Cache-Control: private, max-age=604800, immutable` |
| `GET /media/mosaic/{mosaic_key}/{profile}` | Igual, para composiciones |
| Administración | Estadísticas de almacenamiento, forzar limpieza, reintentar fallidos, invalidar por `layout_version` |

- **`immutable` es legítimo en ambos casos** porque la relación identidad→bytes no cambia nunca (§1). Lo que puede cambiar es **qué identidad corresponde a una entidad**, y eso viaja en el JSON de la entidad, que **no** se sirve con caché larga (§6.1).
- **Autorización**: ticket de media firmado (`res = artwork` o `mosaic`, TTL 24 h, ligado a la sesión) **o** `Authorization: Bearer`. Un ticket vale para **un** recurso y **un** usuario; cerrar la sesión lo invalida en menos de un segundo. Es la aplicación directa de ADR-0006 §9 y la que cierra la tensión §0.1-4 para las imágenes.
- **Forma de la respuesta JSON** (D-41: URL o referencia, nunca bytes):

```
"artwork": {
  "id": "…", "kind": "cover", "inherited": "album",
  "state": "available",           // available | pending | unavailable
  "profiles": ["…"],              // conjunto cerrado que publica el servidor (§4, D-78)
  "url": "/media/artwork/<id>/{profile}?t=<ticket>"
}
```

- **El cliente no codifica cifras de tamaño.** Tras D-78, la escalera es configuración del servidor: el cliente pide el perfil que el servidor publica y trata la lista como cerrada pero no memorizable entre versiones.
- Rate limiting propio por sesión sobre los endpoints de imagen, para que no sirvan de barrido del catálogo.
- **Nunca** se devuelve la URL de origen del proveedor al cliente: el cliente no debe poder ir a YouTube Music (D-41), y además sería una vía de filtrado del proveedor.

### 10. Estado `pending`, fetch-through y fuentes que dejan de servir la imagen

**Regla base**: ninguna petición de catálogo o de biblioteca espera a la red del proveedor. La resolución crea la fila `artwork` en `pending` y encola la obtención.

**Fetch-through acotado**: la primera petición de bytes de un `artwork` en `pending` dispara la obtención con **single-flight** (una sola descarga por `artwork_id` aunque lleguen 30 peticiones simultáneas) y espera como máximo **3 s**. Si llega a tiempo, sirve la imagen; si no, responde `404` con `Retry-After` y el cliente mantiene las iniciales y vuelve a intentarlo más tarde. Así los resultados de búsqueda tienen portada en el primer render sin que ninguna pantalla se bloquee. Sigue siendo **el servidor** quien habla con la fuente, nunca el cliente (D-41).

**Cuando la fuente ya no sirve la imagen:**

1. Fallo de obtención ⇒ `state = failed`, `fetch_attempts += 1`, reintento con backoff exponencial (mismos principios que ADR-0005 §8).
2. Agotados los reintentos, o `404` permanente en **todas** sus `artwork_source` ⇒ `state = permanently_unavailable`. La fila **se conserva**: sigue sirviendo para deduplicar y para no reintentar eternamente. **Este es el motivo por el que los originales persistentes sí van al backup** (§8.6): "re-obtenible" no es una garantía. Si la fila componía un mosaico, el paso a `permanently_unavailable` es un evento **B** del §6.1 y la composición se rehace sin ella.
3. La entidad cae por la cadena del §5 (portada de álbum, luego de artista) y, si no hay nada, el cliente muestra las iniciales.
4. Si más adelante el proveedor devuelve una URL nueva para la misma entidad, entra como un `artwork_source` nuevo y el ciclo se reanuda.
5. **La falta de artwork nunca degrada el catálogo ni la reproducción**: es coherente con D-38 y D-41, donde "metadatos sí, artwork sí, audio no" es un estado normal, y su simétrico "artwork no" también lo es.

### 11. Fronteras

- El artwork pertenece al módulo **Media** (ADR-0003, módulo 4); Catalog guarda solo la referencia `artwork_id`.
- **No existe un `ArtworkProvider`** (ADR-0002 §4): el artwork llega como referencia dentro de los metadatos y su almacenamiento es un servicio del core.
- El worker genera derivados y mosaicos en lote; el API los genera de forma perezosa. Ninguno de los dos expone la URL de origen al cliente.
- **La clave del mosaico la calcula quien posee la lista** (Library para playlists, Personalization para mixes, §6.1 A/C); Media solo **emite** la invalidación por cambio de artwork y **genera** los bytes. Media no conoce playlists ni mixes.
- Las imágenes de artista procedentes de Last.fm quedan sujetas al tope de 100 MB de datos cacheados de sus ToS (`integrations/lastfm.md` §7.2); por eso la fuente preferente de artwork de artista es YouTube Music (D-32).

## Rationale

- Un **único perfil de ingesta por instancia** es lo que hace que la deduplicación por hash funcione de verdad; lo esencial de esa regla es la **unicidad**, no la cifra concreta, y por eso D-78 puede dejar el número abierto sin romper el diseño.
- Fijar el tamaño antes de mirar los diseños habría sido decidir con una suposición: el perfil de ingesta debe derivarse del derivado mayor que alguna pantalla use de verdad, no al revés. Guardar 1000 px si la pantalla más grande pide 640 es pagar almacenamiento por nada.
- Separar `artwork` de `artwork_source` permite las dos deduplicaciones que importan —evitar la descarga y evitar el byte duplicado— sin perder la trazabilidad de por dónde llegó cada imagen, y hace que un cambio de perfil sea un evento acotado y diagnosticable.
- La clave determinista del mosaico convierte la invalidación **de contenido** en un no-problema: no hay caché que purgar porque la identidad del contenido **es** el nombre. Pero la invalidación **de la referencia** sí necesita dueño, y pretender lo contrario era el punto débil del diseño anterior: tres de los cinco casos difíciles cambian la composición sin tocar la lista. Tratar `mosaic_key_current` como caché validable, y no como verdad, hace que un disparador perdido se corrija solo en vez de dejar una imagen equivocada para siempre.
- **Guardar `mosaic_components`** cuesta 4 hashes y es lo que separa "regenerable" de "regenerable si además conservas el dueño y lo recorres": un hash no se invierte, y sin componentes la promesa de reconstrucción del §8.5 y la exclusión de backup de D-79 no serían demostrables.
- **Promover las componentes en la misma transacción en que se calcula la clave** convierte la condición de D-79 en una precondición del sistema en lugar de una coincidencia afortunada.
- Respaldar solo lo irremplazable (D-79) mantiene el backup pequeño y rápido, que es la condición para que un self-hoster lo haga de verdad; y lo excluido es exactamente lo que el sistema ya sabe regenerar solo.
- El fetch-through con single-flight y tope de 3 s es el compromiso honesto entre "todo tiene portada al primer render" (D-41) y "ninguna pantalla depende de la latencia de un tercero".
- Conservar las filas `missing` y `permanently_unavailable` en vez de borrarlas es coherente con el tratamiento del audio en ADR-0004: la identidad sobrevive al fichero.
- Reutilizar los tickets de ADR-0006 evita inventar un segundo modelo de autorización para imágenes, que era el riesgo real de la tensión §0.1-4.
- **Que la cadena del §5 sea independiente del estado de descarga** (D-82) no es una regla nueva sino la consecuencia directa de que `Track.artwork_id` y `AudioAsset` sean referencias distintas desde ADR-0001: si el artwork dependiera del audio, la mitad de las pantallas del prototipo —búsqueda, discografía completa de D-08, liked songs no descargadas de D-38— se verían vacías.

## Consequences

### Positive
- Un álbum de 20 pistas ocupa una portada, no veinte.
- El tráfico contra YouTube Music por imágenes tiende a cero conforme la instancia conoce más contenido, que es justo lo que pide D-41.
- El backup del artwork es pequeño y estable: originales persistentes y base de datos, nada más (D-79), y la exclusión de mosaicos es **verificable**, no confiada.
- **Ningún escenario de los cinco auditados deja un mosaico obsoleto servido por el servidor**, y un disparador perdido degrada a "se corrige en la siguiente lectura", no a "imagen equivocada permanente".
- Las imágenes están autenticadas sin romper la caché del cliente ni exigir cabeceras a widgets que no siempre las propagan.
- Los mosaicos son idénticos en todos los clientes y no se recalculan en cada dispositivo.
- Borrar toda la carpeta de derivados y mosaicos es una operación de mantenimiento segura, y por el mismo motivo es seguro excluirla del backup.
- El estado "sin portada" es un camino normal y previsto, no un error.
- Cualquier fila de cualquier TrackList (D-82) se dibuja igual, descargada o no, sin lógica de artwork por pantalla.

### Negative / trade-offs
- **Mientras el perfil de ingesta no esté fijado, la escalera de derivados tampoco lo está**, así que la UI no puede codificar tamaños y el contrato debe tratarlos como perfiles publicados por el servidor.
- Cambiar el perfil de ingesta más adelante produce una **segunda generación de hashes** para el contenido que se vuelva a bajar, y regenera los mosaicos afectados; es tolerable y acotado, pero hay que saberlo antes de cambiarlo a la ligera.
- La deduplicación por hash es estable **por instancia y por generación de perfil**, no universal; ninguna funcionalidad depende hoy de lo contrario, pero deja de ser una propiedad absoluta.
- **El mosaico de una lista recién creada puede cambiar dos o tres veces en sus primeros minutos**, conforme llegan las portadas. Es correcto y visible; el debounce lo acota pero no lo elimina.
- **La ventana `mosaic_scan_limit` introduce un caso contraintuitivo**: una playlist cuyas únicas portadas están más allá del ítem 50 muestra el artwork genérico. Es determinista y barato, pero hay que poder explicarlo.
- El índice inverso `track_id → listas` que necesita el disparador B es trabajo extra en el módulo Library y en Personalization, y es la parte del diseño que más se degrada con listas muy grandes.
- Los derivados multiplican el número de ficheros pequeños, lo que carga el inodo del sistema de ficheros en catálogos grandes.
- Tras restaurar un backup, la instancia va más lenta hasta que regenera derivados y mosaicos, y una portada cuya fuente desapareció y cuyo original era temporal se pierde definitivamente; es el precio aceptado de no respaldar la caché.
- El fetch-through mete latencia de red en una ruta de servicio de bytes, acotada a 3 s pero presente.
- El presupuesto de almacenamiento puede llegar a un punto en que solo quepa avisar al administrador, porque borrar datos referenciados no es una opción.
- Los tickets por recurso engordan las respuestas JSON de listas largas.
- Guardar filas de artwork permanentemente indisponibles acumula registros que nunca servirán una imagen.

## Qué queda abierto

1. **Cifra del perfil de ingesta y valores de la escalera de derivados**: **no se fijan aquí** (D-78). Son **parámetro de implementación** y se deciden tras inventariar los tamaños reales de móvil, escritorio, reproductor grande, página de álbum y celda de mosaico. La propuesta anterior de 1000 px queda **retirada**, no confirmada. El resto de valores siguen **cerrados por D-59**: TTL temporal de 7 días, gracia de huérfanos de 30 días y presupuesto sin cifra universal, configurable por el administrador.
2. ~~¿El artwork entra en el backup?~~ — **cerrado por D-79** (§8.6): sí el persistente, no la caché temporal, no los derivados, no los mosaicos regenerables **mientras sus componentes sean persistentes**. Queda como trabajo de documentación reflejarlo en el procedimiento de ADR-0004 §8, **incluida la condición**.
3. **Portadas personalizadas de playlist** (fuera de v1 por D-10): el modelo las admite, falta el flujo de subida, sus límites y su moderación. Nota de D-79: una portada **subida** por el usuario **no** sería re-obtenible y tendría que entrar en el backup como contenido persistente; y si alguna vez se admitiera como **componente** de un mosaico, rompería la exclusión del §8.6 para ese mosaico.
4. **Diseño gráfico del mosaico y del artwork genérico de Melora** (composiciones de 2 y 3 elementos, márgenes, `layout_version` inicial). Es la misma revisión de diseños que alimenta el punto 1. **El inventario de tamaños de D-78 debe incluir la celda de fila de TrackList** (D-82), que es la miniatura más repetida del producto.
5. **Valores de arranque de `mosaic_scan_limit` (50) y `mosaic_invalidation_debounce` (60 s)**: son hipótesis sin datos, en la misma categoría que el resto de valores configurables del proyecto. Se calibran con listas e importaciones reales.
6. **AVIF** como formato de derivado adicional, si se confirma su soporte en los objetivos de D-07.
7. **Artwork de artista**: si la mejor fuente resulta ser Last.fm, habría que respetar el tope de 100 MB y la atribución obligatoria de sus ToS.
8. **Precalentamiento**: cuánto artwork conviene obtener por adelantado en una importación grande sin disparar el *pacing* del proveedor. **Un `Download all` de una lista larga (D-82) es el mismo problema**: precalentar el artwork de 500 filas puede disparar el *pacing* del proveedor tanto como una importación, y además es el escenario que más invalidaciones B genera a la vez (§6.1).

## Validation / revisit trigger

Se revisa esta decisión si:
- la deduplicación por hash rinde por debajo de lo esperado (muchos hashes distintos para la misma portada), lo que indicaría que la normalización del §2 es insuficiente o que el perfil de ingesta no se está aplicando de forma uniforme;
- **el estudio de diseños concluye que hace falta más de un perfil de ingesta** (por ejemplo, uno para portadas y otro para imágenes de artista), lo que obligaría a revisar el §2 y a admitir explícitamente varias generaciones de hash;
- se decide cambiar el perfil de ingesta ya en producción, lo que exige planificar la segunda generación de hashes y la regeneración de mosaicos;
- **se observa una lista cuyo `mosaic_key_current` no coincide con su composición vigente durante más de un ciclo de reconciliación**, lo que indicaría que el disparador B del §6.1 no está llegando y que la validación en lectura es la única red de seguridad operativa;
- **la reconciliación denuncia algún `generated_mosaic` con componentes no persistentes**, lo que invalidaría la exclusión de backup del §8.6 y exigiría corrección inmediata, no revisión;
- el coste de las invalidaciones B se vuelve significativo en importaciones grandes, lo que empujaría a subir el debounce o a recalcular solo en lectura;
- el número de ficheros pequeños degrada el sistema de ficheros del despliegue objetivo, lo que llevaría a empaquetar derivados o a generarlos siempre al vuelo;
- YouTube Music deja de permitir la reescritura del sufijo de tamaño, que es el mecanismo en el que se apoya el §2;
- el presupuesto configurado se agota de forma sistemática en instancias reales;
- **una restauración real resulta demasiado lenta o deja demasiadas imágenes ausentes**, lo que obligaría a revisar qué se excluye del backup (§8.6);
- aparece una portada personalizada de playlist o una segunda fuente de metadatos, que ampliarían la cadena del §5 y añadirían contenido no re-obtenible al backup;
- se mide que el fetch-through de 3 s empeora la percepción de la búsqueda, lo que empujaría a precalentar más agresivamente o a devolver siempre `pending`;
- **alguna pantalla acaba mostrando iniciales por el hecho de que la pista no esté descargada**, lo que sería un fallo del §5 frente a D-82 y D-41 y exigiría corrección inmediata.
