# ADR-0007: Sistema de artwork

- Status: Accepted
- Date: 2026-09-12
- **Enmiendas de M27 (2026-10-25), al final del documento:** concreta y enmienda este ADR con `docs/specifications/m27-artwork.md` (§4), aprobada por el owner en **D-248**, y con **D-245**, **D-246** y **D-247** (esta última **cierra D-78**: perfil de ingesta de 1280 px y escalera 192/320/480/720/1200). Lo esencial: BlurHash desde una miniatura diminuta y la portada en un segundo paso; carátulas del catálogo **temporales salvo referencia privada**, con la promoción en la pasada de limpieza ([DA-3]) **salvo los mosaicos**; tras desalojar, la fila vuelve a `pending` y nunca se borra ([DA-4]); una sola forma JSON ([DA-1]); espera acotada a las miniaturas como excepción al §10 ([DA-2]); ritmo propio por host de imagen ([DA-5]); y decodificación en hilos acotados dentro del proceso de la API, con **riesgo aceptado** ([DA-7]). Secciones afectadas: §1, §2, §3 (incluido §3.6), §4, §5, §7, §8.1, §8.4, §9, §10, §11 y "Qué queda abierto".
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
/data/artwork/<hash[0:2]>/<hash>/original.<ext>
/data/artwork/<hash[0:2]>/<hash>/<size>.webp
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

- **El layout hace la regla expresable como exclusión de rutas**, sin lógica a medida: se respalda `**/original.*` bajo `/data/artwork/` y se excluyen `**/<size>.webp` y todo `/data/media/generated/`. Esa es una razón más para no haber mezclado originales y derivados en el mismo nombre de fichero.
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

## Enmiendas de M27 (2026-10-25)

Fuente: `docs/specifications/m27-artwork.md` («spec» en lo que sigue), §4 y su tabla «Enmiendas que escribe A1». La especificación la aprobó el owner en **D-248**, después de la revisión de diseño (`docs/quality/m27-design-review.md`) y de la auditoría de diseño (`docs/quality/m27-design-audit.md`). Decisiones del owner en las que se apoya: **D-245** (BlurHash desde una miniatura diminuta), **D-246** (recorrido de carga, carátulas temporales salvo referencia privada, BlurHash quieto si la portada no llega, excepción de movimiento reducido), **D-247** (tamaños; cierra D-78) y **D-248** (especificación aprobada, riesgo de [DA-7] aceptado, mosaicos en M28 después de M16).

Estas enmiendas **prevalecen** sobre el texto de las secciones que citan. Lo que no citan no cambia. El cuerpo del ADR se deja como estaba para que se vea qué se decidió antes y qué cambia ahora.

### Enmienda M27 a §1 (modelo de datos): alias, BlurHash y desalojo

Spec §1.2 y §1.5; [DA-4].

- **Columnas nuevas de `artwork`:** `blurhash` (nullable, `CHECK char_length BETWEEN 6 AND 64`) y `blurhash_computed_at`; `evicted_at` (nullable); `merged_into_id` (nullable, FK a `artwork`, `CHECK (merged_into_id <> id)`); `next_attempt_at` y `fetch_claimed_until` (nullable, la lease de la reclamación).
- **`content_hash` pasa a ser nullable**, con **índice único parcial** `WHERE content_hash IS NOT NULL` y `CHECK (content_hash ~ '^[0-9a-f]{64}$')`. Una fila sin bytes (pendiente o desalojada) no tiene hash. `mime_type`, `width`, `height` y `byte_size` también son nullables.
- **Se quitan dos columnas del §1:**
  - `local_storage_reference`: la ruta se deriva de `content_hash` (ADR-0004 §3), y una columna que repite un dato derivable sólo puede desincronizarse;
  - `expires_at` (R-L2): la caducidad es `last_accessed_at + artwork_ttl` y se calcula en la consulta de desalojo.
- **`kind` en M27 es sólo `cover | artist`.** `generated_mosaic` y lo que necesita el mosaico (`mosaic_components`) llegan con los mosaicos, que quedan fuera de M27 ([DA-6]; M28, D-248).
- **`id` es un `uuid4` aleatorio**, nunca derivado de la URL (R-M2). Un id calculable desde una URL pública permitiría preguntar a la renovación o a la ruta de bytes si alguien ha visto esa carátula sin haberla visto uno mismo (canal L3, spec §6).
- **`artwork_source`:** FK `artwork_id` **`DEFERRABLE INITIALLY DEFERRED`**, que es lo que permite el `upsert` sin filas huérfanas de spec §1.5; único `(provider, source_url_canonical)`; la versión del normalizador se guarda como `url_normalizer_version`, junto a `ingest_profile_version`.
- **Referencias:** `artist.artwork_id`, `album.artwork_id`, `track.artwork_id`, `followed_external_artist.artwork_id` y `saved_external_album.artwork_id`, todas `uuid NULL` con `ON DELETE RESTRICT`. **No hay `Playlist.artwork_id`** en M27: la portada subida sigue fuera de v1 (D-10).
- **El alias del colapso por hash** (párrafo «Invariante de inmutabilidad») se concreta con `merged_into_id`:
  - el colapso es una transacción: bloquea la superviviente, pone `merged_into_id` en la perdedora, repunta sus `artwork_source` y aplica **compresión de caminos** (`UPDATE … SET merged_into_id = <superviviente> WHERE merged_into_id = <perdedora>`), de modo que **ninguna cadena pasa de un salto** (R-H2);
  - si la perdedora era `persistent`, la superviviente pasa a `persistent`;
  - **las referencias no se repuntan**: quien las lee resuelve el alias con `COALESCE(merged_into_id, id)`;
  - las filas fusionadas no vuelven a cambiar, su estado no se mira nunca (vale el de la superviviente, R-L3) y ninguna reclamación ni desalojo las elige.
- **Matiz a la invariante de inmutabilidad ([DA-4]).** Dice ahora: «una fila **con** bytes no cambia de bytes; una `temporary_ttl` desalojada puede volver con otro `content_hash` si el proveedor recodificó la imagen, y si ese hash ya existe se fusiona con compresión de caminos; una `persistent`, nunca». Es seguro porque una temporal no puede componer mosaicos (enmienda del §7). En el cliente, la caché por `(artwork_id, perfil)` puede seguir mostrando los bytes anteriores, que son la misma portada.
- **Crecimiento de las tablas (R-L7, M5).** Las filas `artwork` y `artwork_source` no se borran nunca (D-246.2). Lo acota la búsqueda externa, 60 por usuario y minuto: el techo teórico es ~3000 filas por usuario y minuto, a ~1 KB el par de filas con índices (~1 GB por millón). El uso real de una instancia de pocos usuarios está en decenas de miles de filas al año. D1 lo deja en el README.

### Enmienda M27 a §2: perfil de ingesta, escalera y normalizador v1 (D-247 cierra D-78)

Spec §1.1 y §1.5 (paso 2); D-247.

- **Perfil de ingesta: 1280 px de lado mayor** (D-247.1). Se pide `=w1280-h1280-l90-rj` para portadas y `=w1280-h1280-p-l90-rj` para artistas (D-247.4: fotos de artista con el mismo perfil, recortadas en cuadrado con `-p`). Si el proveedor tiene menos, se guarda lo nativo.
- **Escalera de derivados WebP (D-247.2):** P1 = 192, P2 = 320, P3 = 480, P4 = 720 y P5 = 1200 px. **Ningún derivado se amplía**: si el original es menor que el perfil, el derivado sale al tamaño del original. Los mosaicos, cuando lleguen, se servirán en P1-P4 (D-247.5).
- **Normalizador versionado, `artwork_url_normalizer_version = 1`**, con **un único parser** (`httpx.URL`), el mismo que usa el descargador del §3 (M2): sólo `https`; host en la lista permitida; se rechazan las IP literales y el `userinfo`; se quita la consulta; se corta tras el último `=`. `source_url_canonical` es lo que queda **más** el tipo (`cover`/`artist`), porque el sufijo de artista lleva `-p`.
- **La miniatura del BlurHash no es un perfil de ingesta** (D-245): se pide reescribiendo el mismo sufijo a un tamaño diminuto, se decodifica en memoria y se descarta sin tocar disco (enmienda del §3). No crea fichero ni hash.

### Enmienda M27 a §3: ingesta en dos pasos, topes, DNS y ritmo por host

Spec §1.3, §1.4 y §1.5; [DA-5]; auditoría M1, M2, M3, L4, L5.

- **Dos pasos** (D-245, D-246.1):
  - **paso 1, miniatura → BlurHash:** se pide la miniatura, se decodifica y se calcula el BlurHash (4 × 3 componentes, sobre la miniatura reducida a 32 px) **en memoria**. Un escritor único guarda los BlurHash en lote; ninguna miniatura pide una conexión del pool. Cola de segundo plano acotada a 2000 en la instancia, con descarte de la más antigua;
  - **paso 2, la portada buena:** bucle `artwork-fetcher` del *lifespan* de la API, con reclamación `FOR UPDATE SKIP LOCKED` y lease de 60 s en una transacción que se cierra antes de descargar. Si la fila no tiene BlurHash, lo calcula también desde la portada.
- **Punto 2 (hosts):** la lista permitida es `yt3.googleusercontent.com`, `lh3.googleusercontent.com`, `yt3.ggpht.com` y, según lo que mida S1b, `i.ytimg.com`. Sólo `https` y el puerto 443; URL con IP literal o con `userinfo`, rechazada. La lista (y el resolutor) se inyecta **sólo en el constructor**, para las pruebas; nunca por configuración de producción.
- **Punto 3 (DNS), sustituido: por lista de permitidas, no de prohibidas (M2).** Una dirección vale sólo si `ipaddress.ip_address(x).is_global`, **después** de desenvolver `ipv4_mapped`, `sixtofour` y `teredo` y comprobar también la IPv4 embebida (y NAT64). **Si falla cualquiera de las direcciones devueltas, se rechaza el host entero.** La conexión se **fija a la IP comprobada** (L4), con `verify` **nunca** a `False`, `Host` explícito y SNI correcto, para que una segunda resolución no cambie el destino. Las redirecciones se siguen a mano, 3 como mucho, y cada salto vuelve a pasar por host y DNS. `trust_env=False`, sin cookies, `User-Agent` fijo y `Accept-Encoding: identity`.
- **Punto 4 (topes), concretado (M1):**
  - **miniatura: 64 KiB y 128 × 128 px; portada: 2 MiB y 2000 × 2000 px**, contados sobre los **bytes ya decodificados**; se rechaza una respuesta con `Content-Encoding` distinto de `identity`, y pronto si `Content-Length` pasa del tope;
  - decodificador: `formats=["JPEG", "PNG", "WEBP"]`, `MAX_IMAGE_PIXELS = 4_000_000` con `DecompressionBombWarning` convertido en error, dimensiones leídas de la cabecera **antes** de decodificar, nada animado ni de varias páginas, y el formato detectado tiene que coincidir con el `Content-Type`;
  - tiempos: portada, 2 s para conectar y 5 s para leer; miniatura en línea, lo que quede del presupuesto de [DA-2]; miniatura en segundo plano, 2 s.
- **Punto 5, ampliado:** **el `original` nunca se sirve al cliente**, sólo los derivados recodificados.
- **Punto 6 (*pacing*), enmendado por [DA-5]: el ritmo se aplica por host de imagen, no por proveedor.** `yt3`/`lh3.googleusercontent.com` son otros orígenes que la API de YouTube Music, y se midieron cero 429 en ~150 peticiones. `ImageHostLimiter`, de la instancia: 12 peticiones simultáneas (8 reservadas para miniaturas y 4 para portadas, que comparten el paso 2 y el *fetch-through*), 20 por segundo como mucho, y con un 429, un 403 o un 5xx frena 30 s, duplicando hasta 10 min. Expone «hay hueco ahora» además de «esperar hueco». **Nunca** alimenta `scheduler_health` ni frena las descargas, y el freno de descargas tampoco frena las imágenes. Sólo la resolución perezosa del catálogo existente (S-bf2) llama a la API de YouTube Music, y ésa respeta `RateLimited`.
- **Punto 7 (publicación), concretado (L5):** temporal **del mismo sistema de ficheros** que el destino, con nombre aleatorio y `O_EXCL`, y `rename`; al arrancar, un barrido borra los temporales huérfanos. La extensión del original sale del **formato detectado**, nunca del `Content-Type` ni de la URL. El `content_hash` leído de la base de datos se valida con `^[0-9a-f]{64}$` antes de construir una ruta.
- **Reintentos de la portada:** 1 min, 5 min, 30 min, 2 h y 12 h. Tras 6 intentos, o tras 2 `404` seguidos en todas sus fuentes, `permanently_unavailable`. Un fallo de la miniatura no consume intentos de la portada.
- **Un solo proceso de API.** Los limitadores, el *single-flight* y el registro de interés (ADR-0009, enmienda de M27) son «de la instancia» porque la API es un proceso (`uvicorn` sin `workers`, spec §0). **Si algún día se añaden `workers`**, pasan a ser por proceso y hay que revisar spec §1.9, §1.10 y [DA-5].

#### [DA-7] Las imágenes se decodifican en el proceso de la API, en hilos acotados; riesgo aceptado

Spec §4 [DA-7], §1.4 y §6; auditoría M4; **riesgo aceptado por el owner en D-248**.

- **Decisión:** un único ejecutor `image_cpu` de **4 hilos** (`asyncio.to_thread` con semáforo) para **toda** operación de Pillow: miniatura (paso 1), portada y hash (paso 2) y derivados (que dentro usan 2 como mucho). Va fuera del bucle de eventos; Pillow suelta el GIL al decodificar. Nadie llama a Pillow directamente. Los derivados esperan como mucho **2 s** a un hueco; si no lo hay, `404 artwork.pending` con `Retry-After: 5`.
- **Por qué no un `ProcessPool` ni el worker:**
  - la amenaza es que un fallo de memoria del decodificador llegue a las credenciales de la base de datos y a la clave HMAC. Un `ProcessPool` con `fork` copia la memoria del padre, **clave incluida**: aísla caídas, no la revelación;
  - sólo aislaría de verdad un contexto `spawn`, con la función en un módulo hoja que no importe ajustes ni motor, el entorno limpio (las credenciales llegan por variables de entorno a todo el contenedor) y un `RLIMIT_AS` que sólo existe en Linux. Es un subsistema nuevo para un riesgo que hoy es bajo;
  - el worker tiene sus propias credenciales y no es menos sensible; además la ingesta vive en el *lifespan* de la API.
- **Riesgo aceptado, dicho tal cual:** un RCE en libwebp/libjpeg/libpng a través de una imagen manipulada **alcanzaría la clave HMAC de los tickets y las credenciales de `melora_app`**.
- **Lo que lo hace improbable, y que son condiciones de las piezas:**
  - la URL sale sólo del proveedor y de cuatro hosts de la CDN de Google, que recodifica;
  - `formats=["JPEG","PNG","WEBP"]`, cabecera comprobada antes de decodificar, tope de píxeles y nada animado;
  - A2a fija una versión reciente de Pillow, y D1 escribe en el README que la imagen de `api` se reconstruye con cada parche de seguridad de libwebp/libjpeg/libpng o de Pillow.
- **Cuándo se revisa (cualquiera de las tres):** un host fuera de la CDN de Google en la lista permitida; la portada subida de playlist (D-10), que trae imágenes del usuario; o un CVE en un decodificador en uso sin parche disponible. Entonces se pasa a un proceso `spawn` aislado como el descrito, que queda como mejora (`docs/improvements.md` §29.25, D-248).
- **Esto enmienda también el reparto de trabajo del §4 y del §11.** El §4 decía que las cargas masivas «las precalienta el worker» y el §11 que «el worker genera derivados y mosaicos en lote». En M27 **el worker no interviene**: la ingesta, los BlurHash y los derivados corren en los bucles del *lifespan* de la API y en `image_cpu`. Los derivados siguen siendo perezosos, en el primer `GET`. El precalentamiento masivo sigue abierto («Qué queda abierto», punto 8; spec §11), y el reparto de los mosaicos se decide con ellos (M28).

### Enmienda M27 a §5: la cadena con alias y BlurHash

Spec §1.6 y §3.5; D-246.3.

- Cada eslabón se resuelve primero a su superviviente (`COALESCE(a.merged_into_id, a.id)`), y se toma el **primer eslabón no nulo cuyo estado, el de la superviviente, no sea `permanently_unavailable`** (R-L3). `inherited` dice de qué eslabón salió. El objeto lleva el id de la **superviviente**.
- La cadena se resuelve **en la misma consulta** que ya lee las filas, nunca con una consulta por fila.
- **El bullet de D-82 cambia en un punto:** con un `artwork` en `pending`, el cliente pinta el **BlurHash** si lo hay, y las iniciales sólo si no lo hay (D-245). Si la portada falla o tarda, el BlurHash se queda quieto y **no se vuelve a las iniciales** (D-246.3; enmienda del §10). Lo que no cambia: nunca iniciales por el hecho de que la pista no esté descargada.
- `last_accessed_at` se escribe en lote **después de responder**, y sólo si tiene más de un día.

### Enmienda M27 a §7: temporal salvo referencia privada; promoción en la pasada ([DA-3])

Spec §1.11 y §4 [DA-3]; **D-246.2**.

- **La fila «Artwork de una entidad del catálogo referenciada → `persistent`» deja de valer.** Una carátula del catálogo que ningún usuario tiene relacionada es **`temporary_ttl`** (7 días sin uso, D-59). Es `persistent` sólo si algún usuario tiene algo suyo relacionado. La lista cerrada de referencias de M27 es la de spec §1.11: `track_like`, `playlist_item`, `listen` y `track_asset` (que promocionan **todos** los eslabones no nulos de la cadena de la pista), `saved_album` (el álbum), `followed_artist` (el artista), y `saved_external_album` y `followed_external_artist` (su propio `artwork_id`). **`display_snapshot.artwork_id` no cuenta**: un ítem que se descarga se promociona por `track_asset`.
- **El alias se resuelve en el lado referenciado** (R-H1): una referencia a `X` cuenta para `COALESCE(X.merged_into_id, X.id)`, en la promoción y en el desalojo por igual.
- **La promoción ya no va «dentro de la misma transacción que crea la referencia»: va en la pasada de limpieza** (bucle `artwork-janitor`, cada hora, en lotes de 500), y promociona las temporales con referencia **estén caducadas o no**. Motivo: hacerlo en la escritura obligaría a tocar seis caminos de escritura en cuatro módulos, algunos en el worker con permisos restringidos (0038); la pasada vive sólo en Media y sólo devuelve ids de `artwork`.
- **Lo que se garantiza:** una carátula con referencia —directa o a través de un alias— **cuando se evalúa la sentencia de desalojo** no pierde nunca su fichero; la comprobación va en la misma sentencia que la marca, y el fichero se borra después del `COMMIT`. **Lo que queda abierto, aceptado por D-246.2:** una referencia creada en una transacción concurrente que aún no ha confirmado. En ese caso sólo se pierde el **fichero**; la fila, el BlurHash y la fuente se quedan, y el paso 2 vuelve a bajar la portada. Desfase con el backup (D-79): una hora como mucho.
- **Esto no vale para los mosaicos.** La regla del §7 y del §8.6 —las componentes de un mosaico son `persistent` **en la misma transacción** que publica su clave— **no se relaja**. Llega con los mosaicos (M28) tal como está escrita, y a ella **no** se le aplica [DA-3].
- La promoción sigue siendo de un solo sentido, y sobrevive al colapso por hash (enmienda del §1).

### Enmienda M27 a §8.1 y §8.4: la fila no se borra; presupuesto antes de publicar

Spec §1.5 (paso 2), §1.7 y §1.11; [DA-4]; auditoría M3.

- **§8.1:** la fila `artwork`, sus `artwork_source` y su `blurhash` **no se borran nunca** (D-246.2); caduca el fichero. La frase «si tampoco eso, se borra» queda sin efecto. **Tras desalojar, la fila vuelve a `pending`** ([DA-4]), con `content_hash = NULL`, `evicted_at = now()` y `fetch_attempts = 0`; no hay estado `evicted` nuevo, y no se reutiliza `missing`, que sigue siendo la anomalía de la reconciliación (§8.5). El desalojo es `SELECT … FOR UPDATE`, la referencia comprobada **en la misma sentencia** (`NOT EXISTS`), `COMMIT`, y **sólo entonces** se borran el original y los derivados. Si alguien vuelve a ver la carátula, el BlurHash sale al instante de la base de datos y el paso 2 vuelve a bajar sólo la portada.
- **Caducidad:** `last_accessed_at + artwork_ttl` (7 días, D-59), sin columna `expires_at`.
- **§8.4, presupuesto comprobado antes de publicar (M3):** si publicar un original dejaría el uso por encima de `artwork_storage_budget`, o el volumen por debajo de `artwork_min_free_bytes` (por defecto 1 GiB), **no se publica**: `next_attempt_at = now() + 30 min`, sin consumir un intento, y aviso en el registro. Antes de negarse, se desaloja por LRU **un lote** de temporales en el momento. El uso se estima como `SUM(byte_size) × 2` (original más derivados); S7b mide la proporción real y, si pasa de 1, se cambia el factor. Si las `persistent` pasan del 80 % del presupuesto, aviso en el registro. Con poco espacio libre, un derivado se sirve **sin guardarse**.
- **«Nunca se borra un `original` referenciado»** se mantiene con la ventana aceptada de [DA-3] descrita en la enmienda del §7.
- **Lo que M27 no construye:** la pasada de huérfanos persistentes (§8.2), los mosaicos (§8.3) y la reconciliación (§8.5) no están en la especificación. Si se construyen, la fila sigue sin borrarse (D-246.2).
- §8.6 no cambia; su reflejo en ADR-0004 §8 lo escribe la pieza D1.

### Enmienda M27 a §9: una sola forma JSON ([DA-1]), ruta y caché

Spec §1.7, §1.8, §2.1, §2.2, §2.4 y §2.6; [DA-1]; Aud-C7, Aud-C8.

- **Ruta:** `GET /api/v1/media/artwork/{artwork_id}/{profile}`. La de mosaicos llega con ellos (M28).
- **La forma de la respuesta JSON del §9 se sustituye por la de spec §2.1**, que prevalece también sobre ADR-0011 §7:

  ```
  "artwork": {
    "artwork_id": "…uuid",
    "state": "available",        // available | pending | unavailable; desconocido ⇒ pending
    "blurhash": "…",             // o null hasta que exista
    "inherited": "album",        // none | album | artist
    "url": "/api/v1/media/artwork/<id>/{profile}?ticket=…",   // null si unavailable
    "expires_at": "…"            // caducidad del ticket de url
  }
  ```

  - **`artwork_id` y no `id`**, que es el nombre de ADR-0011 §7 y evita confundirlo con el id de la entidad que lo contiene;
  - **sin `profiles` por fila**: se publican una vez en `GET /api/v1/server` como `artwork_profiles` (`p1`…`p5`, con `max_px`); los nombres son opacos y el cliente sigue sin codificar cifras;
  - **sin `kind`, sin `width`/`height`** y sin nada que afine el canal lateral L3 (`fetched_at`, `persistence`, `last_accessed_at`);
  - si la cadena no da nada, `"artwork": null`;
  - el mapeo del estado interno al de la red es el de spec §2.2 (`failed`, `missing` y desalojada ⇒ `pending`; `permanently_unavailable` ⇒ `unavailable`), siempre el de la superviviente.
- **Un ticket por fila, con `{profile}` en plantilla**, firmado también en `pending` (es lo que permite el *fetch-through* cuando el canal está caído). Lleva `prf="*"` sólo en la ruta de artwork (ADR-0006 §9, enmienda de M27). TTL de 24 h.
- **Autorización:** se comprueban primero `profile` en el conjunto cerrado e `artwork_id` UUID, sin tocar disco (si no, `404`); después el ticket o `Authorization: Bearer`. Con ticket, la sesión se comprueba **viva en cada petición** (Aud-C7) y se exige sesión, **no** `playback.use`. Se autoriza contra el `artwork_id` **pedido** y después se sigue `merged_into_id` un salto.
- **`Cache-Control: private, max-age=<segundos que le quedan al ticket>, immutable`** (86400 con Bearer), en lugar de los 604800: sigue la regla del audio. `immutable` sigue siendo cierto porque **el cliente guarda en caché por `(artwork_id, perfil)`**, no por URL (riesgo anotado en D-245: con la URL como clave, cada renovación del ticket volvería a bajar todas las portadas). `ETag: "<content_hash>-<perfil>"` y `304` con `If-None-Match`.
- **Errores** (spec §2.6): `404 artwork.pending` con `Retry-After: 5`; `404 artwork.unavailable` sin `Retry-After`; `401` sin los motivos del ticket en el cuerpo; `429` con `Retry-After`. **Un id desconocido se responde igual que una fila `pending`** (L1).
- **Límites:** 600/min por sesión y 1200/min por usuario. `ticket=` se redacta en los registros.

### Enmienda M27 a §10: espera acotada a las miniaturas ([DA-2]) y BlurHash quieto

Spec §1.7, §1.9 y §4 [DA-2]; **D-246.1**, **D-246.3**.

- **Excepción escrita a la «regla base»** (D-246.1, opción c). En las respuestas de lista y detalle que enumera spec §2.3, se espera **sólo a la miniatura** y sólo en las filas sin BlurHash: **400 ms de reloj por respuesta** (no por fila), **8 a la vez** y **24 filas** como mucho, las primeras en el orden de la respuesta. **No se espera nada** si el cupo de miniaturas de [DA-5] no tiene hueco inmediato. La espera va antes de serializar, fuera de cualquier transacción y sin retener una conexión del pool. Lo que no llega sale con `blurhash: null`, sigue en segundo plano sin cancelarse y se anuncia por `artwork.changed` (ADR-0009, enmienda de M27). Como mucho 48 miniaturas en cola o en vuelo por sesión. Las descargas (`display_snapshot`) y los eventos **nunca** esperan.
- **Por qué 400 ms:** una miniatura en frío tiene un p90 de 118-160 ms, así que con 8 a la vez y la conexión reutilizada caben 24 en 2-3 idas y vueltas; es una décima parte del presupuesto de clic de 5 s de ADR-0020 §6.1; y no llega al segundo a partir del cual Fluent pide un indicador.
- **La portada buena nunca se espera en las rutas de listas.** La única espera de la portada es la de 3 s del *fetch-through*, que se mantiene con dos condiciones nuevas: sólo adelanta la descarga si la fila es **reclamable** (la condición y la lease del paso 2) y si hay hueco en el cupo de portadas; si no, `404 artwork.pending` inmediato, sin saltarse el calendario de reintentos. La espera de 3 s va **sin conexión del pool abierta**.
- **D-246.3: si la portada tarda más de 5 s o falla, se queda el BlurHash quieto**, no las iniciales. «El cliente mantiene las iniciales» (párrafo del *fetch-through*) pasa a ser «el cliente mantiene el BlurHash, o las iniciales si no lo hay». Con `unavailable`, BlurHash quieto si lo hay; si no, iniciales.
- **Movimiento reducido (D-246.4):** «cargando» y «falló» se ven igual, el BlurHash quieto. Es una excepción escrita a R7/R11 de `docs/architecture/ui-feedback-guide.md` («3 bis»).

### Enmienda M27 a §11 (fronteras)

Spec §1.5 y §1.10.

- El reparto API/worker de este apartado lo enmienda [DA-7] (arriba): en M27 todo el trabajo de imagen corre en la API.
- **Media es el único emisor de `NOTIFY melora_artwork`**, desde `media/artwork_notify.py` (ADR-0027, enmienda de M27).
- Sigue sin existir un `ArtworkProvider`, y la URL de origen sigue sin llegar nunca al cliente.

### Enmienda M27 a «Qué queda abierto»

- **Punto 1, cerrado por D-247:** perfil de ingesta de 1280 px y escalera P1-P5 (enmienda del §2).
- **Punto 4:** el diseño gráfico del mosaico sigue abierto y va con los mosaicos, **M28**, que el owner fija **después de M16** (D-248, O1).
- **Punto 8 (precalentamiento):** sigue abierto; queda fuera de M27 (spec §11).
- **Nuevo:** el aislamiento de la decodificación en un proceso `spawn`, sólo si se cumple un disparador de [DA-7] (`docs/improvements.md` §29.25).


## Enmienda 2026-10-27 (D-253)

La raíz de las carátulas pasa de `/data/media/artwork/` a `/data/artwork/`, un volumen Docker propio (un volumen anidado bajo `media:ro` falla en Docker 29.8.0: `mkdirat ... read-only file system`). La regla de respaldo de la línea 235 aplica a `/data/artwork/`: se respalda `**/original.*` y se excluyen los `<size>.webp`.



## Enmienda (D-277), 2026-10-28: el servidor elige las teselas, el cliente las coloca

Origen: **D-277** (alcance de M28 elegido por el owner sobre `docs/discovery/m28-mosaics-inventory.md` y
`docs/research/playlist-mosaics.md`) y la decisión técnica del orquestador recogida allí (opción B del inventario §3).
Contrato y piezas: `docs/specifications/m28-mosaics.md`. Afecta a §1, §4, §6, §6.1, §7, §8.3, §8.5, §8.6, §9 y a la
opción 4 de «Options considered». **Sólo playlists**: los mixes (M23) no están construidos y, cuando lleguen, decidirán
si reutilizan esta forma o la del §6 original.

**Qué cambia en el §6.**
- No se compone ninguna imagen. Al **leer** una playlist, el servidor calcula su composición —regla base del §6.1, que
  se conserva: *la composición es la verdad y recalcularla es una consulta indexada sin imagen*— y la devuelve como
  `artwork_tiles`: una lista de **0, 1 o 4** objetos `artwork` ordinarios (forma de la enmienda M27 a §9, [DA-1]). El
  cliente los coloca en 2×2 sin separación, con el radio del sitio sobre el conjunto.
- Composición (D-277): se recorren los ítems con `position < mosaic_scan_limit` (50, sin cambios) en orden; cada pista
  aporta **su** carátula resuelta por la cadena del §5 (la misma que pinta su fila); se descartan las no válidas y las
  repetidas; 4 distintas ⇒ 4 teselas; **1-3 ⇒ una sola, la primera** (sustituye la «composición adaptada» de 2-3);
  0 ⇒ lista vacía y el cliente pinta **degradado con iniciales** (sustituye el «artwork genérico de Melora»).
- «Válida» se amplía: estado de red `available`, **o** `pending` con BlurHash ya calculado. Motivo: con sólo
  `available`, una playlist recién importada se quedaría en degradado y nada avisaría al cliente; una tesela `pending`
  con BlurHash entra en el registro de interés de la sesión (enmienda M27, spec m27 §1.10) y su llegada viaja por
  `artwork.changed` sin releer la playlist.
- **Deduplicación nueva** (el §6 no deduplicaba): clave `content_hash` de la superviviente; si aún no lo tiene, su
  `artwork_id`. Dos álbumes con la misma imagen cuentan como una. Divergencia con Spotify, que (según terceros)
  deduplica por álbum: propia y dicha como propia.
- **No se construyen:** `mosaic_key`, `layout_version`, `kind = generated_mosaic`, `mosaic_components`,
  `mosaic_key_current`, el fichero `/data/media/generated/mosaic/<key>.webp` del §4 ni la ruta `GET /media/mosaic/…` del
  §9. Sin migración. `Playlist.artwork_id` y el campo `artwork` del resumen (siempre `null`) quedan reservados a la
  portada subida (D-10, fuera de v1), que tendría prioridad sobre las teselas.

**§6.1 (ciclo de vida).** Al no haber puntero cacheado no hay nada que invalidar: los disparadores A, B, D y E
desaparecen para playlists, y con ellos el debounce de B en el worker y la pasada de reconciliación del §8.5 para
mosaicos. Lo que sigue vigente es la frase final del §6.1: *la frescura viene del payload*. El cliente relee tras sus
propias mutaciones (spec m28 §3.1); un cambio desde otro dispositivo se ve en la siguiente relectura (degradación
aceptada, la misma que el nombre o el recuento). Los cinco casos auditados se resuelven todos por construcción al leer.

**§7 / §8.3 / §8.6.** La fila «Mosaico de playlist o mix» del §7 y la limpieza de mosaicos a 7 días del §8.3 no aplican.
La precondición del §8.6 (toda componente es `persistent`) se cumple sin trabajo nuevo: las teselas salen de pistas
referenciadas por `playlist_item`, y la promoción de M27 (spec m27 §1.11) ya pasa a `persistent` todos los eslabones de
su cadena, con el desalojo re-comprobando la referencia en la misma sentencia.

**Opción 4 de «Options considered».** Sus dos motivos de rechazo no aplican a esta forma: los resultados no divergen
porque **el servidor elige** las componentes y el layout, y el «trabajo repetido» del cliente es maquetar ≤4 imágenes
que su caché por `(artwork_id, perfil)` ya suele tener (las filas de la playlist son las mismas carátulas). Lo que sigue
rechazado es que el cliente **elija** las componentes.

**Coste aceptado.** Hasta 4 peticiones de imagen por portada en vez de 1 (perfil por celda: media caja, normalmente
P1); se pierde compartir un fichero de mosaico entre playlists, que sin fichero no aplica; `GET /me/playlists` lee
≤ 50 × N ítems en una sola sentencia (N ≤ 1000).

**Referencias cruzadas, sin editar esos ADR:** ADR-0006 §9 `res=mosaic` (y `MediaResource.MOSAIC`, `media/ticket.py:71`)
y ADR-0009:249 `playlist.artwork_changed` quedan **reservados y sin uso**; ADR-0011 §7 y su conflicto `{profile}` en
la ruta de mosaico dejan de ser bloqueantes. «Qué queda abierto», punto 4 (diseño gráfico del mosaico): **cerrado por
D-277** para playlists.

**Revisitar si:** el coste de 4 imágenes por portada se mide como problema en la barra lateral o en Library; los mixes
(M23) necesitan una portada compartible entre usuarios; o se decide la portada subida.
