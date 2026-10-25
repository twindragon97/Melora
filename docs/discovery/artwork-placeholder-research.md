# Placeholder de portada mientras carga: qué hacen las apps y qué técnica usar

- Fecha de verificación: **2026-10-25**. Investigación de `integration-researcher`; no hay código cambiado.
- Pregunta del owner: *qué enseñan Netflix, Spotify y otras apps mientras carga la portada* (él recuerda «un
  blur sacado de una especie de código hexadecimal, y luego carga la portada real»).
- Regla aplicada: `.claude/rules/look-at-spotify-first.md`. Cada dato lleva su tipo de fuente:
  **[O]** = oficial (documentación, repositorio o blog del fabricante), **[T]** = terceros (foros, librerías no
  oficiales), **[I]** = inferencia mía, **[NV]** = buscado y no verificado.

## 0. Estado actual de Melora (medido en el árbol)

- El servidor devuelve hoy `"artwork": None` en todas las rutas (`interfaces/http/routes/{catalog,search,library,playlists}.py`,
  `interfaces/http/track_row.py`): la carátula real **aún no está implementada**.
- `MeloraClient/lib/ui/artwork_image.dart` pinta solo el degradado con iniciales; su comentario ya prevé que la
  imagen vaya **encima** y el degradado quede de respaldo «cuando falte o esté cargando».
- `MeloraServer/pyproject.toml` no tiene librería de imágenes (ni Pillow ni pyvips). El ADR-0007 §3–§4 la va a
  necesitar de todos modos (decodificar para validar y generar derivados WebP).
- Conclusión: es el momento barato de decidirlo, antes de que exista el contrato real del objeto `artwork`.

## 1. Qué hace cada app mientras carga la portada

| App | Qué se ha encontrado | Fuente |
|---|---|---|
| **Spotify** | Cuando la portada no carga (web, escritorio, iOS), queda un **cuadro gris con una nota musical**; un usuario vio además el icono de imagen rota un instante antes. | [T] foros de Spotify Community [1][2][3] |
| Spotify | Tiene un **servicio interno de extracción de color** por portada: devuelve `raw` (`#RRGGBB`), `dark` y `light`, con un indicador de *fallback*. Es lo que alimenta los degradados de fondo. | [T] spotifyscraper [4], Spicetify `colorExtractor` [5] |
| Spotify | **No se ha encontrado** ninguna prueba de que use ese color, ni BlurHash ni otro hash, como placeholder **mientras carga**. Tampoco documentación oficial del tema. | [NV] |
| **Apple Music** | La **API oficial** entrega en cada objeto `Artwork` un `bgColor` («*the average background color of the image*») y cuatro `textColor1..4` para texto encima, junto a `width`, `height` y la URL plantilla `{w}x{h}`. Es un **color en hex que viaja en el JSON junto a la referencia**. | [O] Apple Music API, `Artwork` [6] |
| Apple Music | Que la app de Apple pinte ese `bgColor` mientras carga la imagen es **probable pero no verificado**. El campo existe para pintar el fondo antes de tener la imagen. | [I] |
| **Tidal** | Las librerías no oficiales solo modelan `cover` (un UUID) y `video_cover`; ningún campo de color ni de hash. | [T][7] · comportamiento visual [NV] |
| **Deezer** | El objeto álbum de su API pública trae `cover`, `cover_small…cover_xl` y `md5_image` (el identificador de la imagen), según librerías de terceros; ningún color ni hash de placeholder. | [T][23] · comportamiento visual [NV] |
| **YouTube Music** | Búsqueda sin resultados sobre su placeholder de carga: solo noticias de rediseños y de una caída. | [NV] |
| **Netflix** | No se encontró nada en su TechBlog sobre placeholders de imagen. No es una app de música, así que pesa poco aquí. | [NV] |
| **Jellyfin** (servidor multimedia self-hosted, el caso más parecido a Melora) | El servidor **calcula un BlurHash por imagen** al indexar y lo devuelve en la API (`BaseItemDto.ImageBlurHashes`, mapa tipo de imagen → etiqueta → hash). | [O] SDK TypeScript de Jellyfin [8], fuente `ItemImageInfo.cs` [9] |
| **Wolt, Mastodon, Signal** | Usan BlurHash (lista de usuarios del repositorio). | [O] README de BlurHash [10] |

**Lo que recuerda el owner** encaja con **BlurHash**: es una cadena corta de unos 20–30 caracteres en
**base83** que parece «código raro», no hexadecimal. Un color dominante en `#RRGGBB` sí es hex, pero no produce un
blur. Las dos técnicas están en el mercado: **las apps de música que se han podido comprobar usan color**
(Apple oficialmente, y Spotify extrae color aunque no se ha comprobado que lo use para la carga), y **el blur lo usan
mensajería, redes sociales y servidores multimedia** (Jellyfin).

## 2. Técnicas comparadas

Las cifras de tamaño son **por portada**, como aparecerían en el JSON (campo más clave entre comillas).

| | **BlurHash** | **ThumbHash** | **Color dominante/medio (hex)** | **LQIP inline (≈16 px, base64)** | **JPEG progresivo** |
|---|---|---|---|---|---|
| Payload | 22 caracteres (3×3) · 28 (4×3) · 36 (4×4) [I: fórmula del formato, 6 + 2·(nx·ny−1)] | 21 bytes en la demo oficial [O][11] ⇒ ~28–36 caracteres en base64 | 6 caracteres | ~100–400 bytes [I] | 0: no va en el JSON |
| Con clave en el JSON | ~36–50 B | ~43–51 B | ~17 B | ~120–420 B | 0 |
| Aspecto | Degradado suave de colores; sin detalle | Algo más de detalle y color más fiel que BlurHash, mismo tamaño [O][12] | Bloque de un solo color | Miniatura borrosa real, la más fiel | Imagen que se va enfocando |
| Coste en servidor | Reducir a ~32 px y codificar: milisegundos [O: «encode on small thumbnails»][10] | Reducir a ≤100×100 y codificar [T][13]: milisegundos a decenas en Python puro [I] | Casi nulo (reducir a 1×1 o cuantizar) [I] | Reducir y codificar a WebP: milisegundos [I] | Recodificar el original; choca con el ADR (abajo) |
| Coste en cliente | Decodificar unos 32×32 px; el README avisa de que decodificar grande en el hilo de UI es lento y que pequeño y escalado va bien [O][10] | ~12–17 µs por decodificación en M1, según el autor de `fast_thumbhash` [T][14] | Ninguno | Decodificar una imagen pequeña | Lo hace el códec |
| Licencia | MIT [O][10] | MIT [O][12] | n/a | n/a | n/a |
| **Flutter** | `flutter_blurhash` 0.9.1, **editor verificado fluttercommunity.dev**, MIT, ~1,7 k likes, última versión hace ~18 meses, todas las plataformas, con modos de optimización del decodificador [T: pub.dev][15] | `thumbhash` 0.1.0+1 y `flutter_thumbhash` 0.1.0+1: **sin verificar, ~3 años sin versión, 4–5 likes**; `fast_thumbhash` 1.2.1: sin verificar, hace ~8 meses, 3 likes [T: pub.dev][14][16][17] | Nada: `Color(0xFF…)` | `Image.memory` | El `Image` de Flutter no pinta pasadas parciales [I, no verificado] |
| **Python** | `blurhash-python` 1.2.2 (ene-2024, MIT, extensión C, mantenida por Wolt) [T: PyPI][18]; `blurhash` 1.1.5 (ago-2025, MIT, Python puro, sin dependencias) [T: PyPI][19] | `thumbhash-py` 0.1.2 (mar-2023, un mantenedor, solo codifica, Pillow opcional) [T: PyPI][13]; `thash`, `thumbhash-python` [T, sin datos de versión] | Pillow (que hará falta de todos modos) | Pillow | Pillow |
| Transparencia | No | **Sí** [O][12] | No (salvo con alfa en hex) | Sí (WebP) | No |
| Relación de aspecto | No, pero `artwork` ya guarda `width` y `height` | **Sí**, la codifica [O][12] | No (ídem) | Sí | Sí |

Notas que cambian la lectura de la tabla:

- **El JPEG progresivo queda descartado.** Los derivados que sirve Melora son **WebP** (ADR-0007 §4), y WebP no
  tiene modo progresivo. Además, en una lista de 48 px no se aprecia.
- **El LQIP inline se come el presupuesto**: unas 10 veces lo que ocupa un hash. Va contra el espíritu de «el JSON
  lleva una referencia, nunca bytes» (D-41), porque es literalmente una imagen en el JSON.
- **Un BlurHash ya contiene el color medio.** El formato es: carácter 1 = tamaño, carácter 2 = AC máximo, **caracteres
  3–6 = componente DC** (índices 2–5 contando desde 0), que es el color medio. ThumbHash también lo expone
  (`thumbHashToAverageRGBA` en la implementación de referencia [12]). Un solo campo sirve para las dos cosas sin enviar
  el color aparte [I, por el formato].
- **El color medio no es el color de los fondos de Spotify.** Los degradados de Spotify usan una variante ajustada
  para contraste (`dark`/`light`) [T][4]. Si algún día se quieren fondos así, es otro campo y otra decisión. **Aquí
  solo se habla del placeholder.**
- **Transparencia:** las portadas del proveedor son JPEG opacos. El soporte de alfa de ThumbHash no aporta nada hoy.

## 3. Transición de placeholder a imagen

Fuentes: los valores por defecto oficiales de `FadeInImage` son **700 ms `easeIn`** de entrada y **300 ms
`easeOut`** de salida [O][20]. La escala de duraciones de Material es `short4 = 200 ms`, `medium1 = 250 ms` [O][21].
`ImageFrameBuilder` expone `wasSynchronouslyLoaded`: si es `true`, la imagen ya estaba disponible y se pinta en el
primer frame [O][22].

Propuesta [I, propia]:

1. **El placeholder se queda debajo y la imagen aparece encima.** No hay fundido cruzado, así que la opacidad total
   nunca baja de golpe. Es el `Stack` que `ArtworkImage` ya tiene.
2. **200 ms (`Durations.short4`) con `Curves.easeOut`.** Los 700 ms de `FadeInImage` se ven lentos en una lista que se
   desplaza. Para la portada grande del reproductor y para el hero se puede llegar a 250–300 ms.
3. **Sin fundido si `wasSynchronouslyLoaded`** (imagen ya en la caché de memoria). Si no, volver a una lista
   parpadearía en cada fila.
4. **Con `MediaQuery.disableAnimations` o `reduceMotion`, duración cero**: la imagen sustituye al placeholder en
   seco, como exige `.claude/rules/ui-feedback.md` §5. El placeholder sigue pintándose, porque no es animación.
5. **Riesgo aparte, fuera de esta pregunta:** la URL lleva el ticket (`?t=<ticket>`, ADR-0007 §9), y la caché de
   imágenes de Flutter usa la URL como clave. Al renovarse el ticket, la misma portada se volvería a descargar y a
   fundir. La clave de caché debería ser `artwork_id + perfil`, no la URL. Conviene que lo mire quien implemente el
   cliente.

## 4. Encaje con el ADR-0007

- **Dónde se guarda:** una columna nullable en `artwork` (por ejemplo `placeholder_hash`), calculada en la ingesta,
  en el mismo trabajo que ya decodifica la imagen para validarla (§3.4). Como **los bytes de una fila nunca cambian**
  (invariante del §1), el hash se calcula **una vez y no se invalida jamás**. Si un día cambian los parámetros
  (componentes 3×3 → 4×4), conviene versionarlo como `ingest_profile_version`. Las filas que ya existan se rellenan
  con un trabajo de backfill. [I]
- **Si viaja en el JSON:** sí, dentro del objeto `artwork` del §9, junto a `state`. Es metadato derivado de una
  imagen que el usuario ya está autorizado a ver, así que no filtra nada nuevo. **Ojo con lo aprendido en la memoria
  «Aditivo no basta si el parser discrimina»:** el campo tiene que ser opcional, y ningún parser puede elegir tipo por
  su presencia.
- **`pending` (sin hash todavía):** se mantienen **las iniciales sobre el degradado**, como hoy (D-41, D-82).
  Consecuencia honesta: en el **primer render de una búsqueda**, que es justo el caso del fetch-through de 3 s
  (§10), la portada casi siempre está `pending`, así que el hash **no ayuda**. Ayuda en todo lo demás: biblioteca,
  playlists, el reproductor y cualquier lista ya vista, donde la imagen está `available` en el servidor pero sus bytes
  aún no están en el dispositivo. El paso `pending` → `available` llega por la siguiente lectura del JSON o por el
  evento de entidad (ADR-0009). Mientras tanto se funde de iniciales a imagen.
- **`unavailable`:** iniciales, sin cambios.
- **Mosaicos:** el mosaico se genera **de forma perezosa** (§4, §6.1), así que al construir el JSON su imagen puede no
  existir todavía, y su hash tampoco. Opciones [I, propias]:
  - (a) el objeto `artwork` del mosaico lleva los hashes de sus componentes en orden (≤4, sacados de
    `mosaic_components`, que ya está en la base de datos) y el cliente los compone con el mismo diseño de 1/2/3/4
    celdas;
  - (b) se usa solo el hash de la primera componente;
  - (c) se calcula el hash del mosaico al generarlo y, mientras no exista, iniciales.

  Recomiendo **(a)**: cuesta ~150 B por playlist o mix, que son pocas por respuesta, y no exige generar la imagen
  antes. El caso `tile_count = 0` usa el artwork genérico de Melora, sin hash.
- **Tamaño extra en una lista de 500 pistas**, peor caso con 500 portadas distintas (en una lista real muchas pistas
  comparten portada de álbum, §1, y el coste baja): color ~**8,5 KB**; BlurHash 3×3 ~**18 KB**, 4×3 ~**21 KB**;
  ThumbHash ~**22–26 KB**; LQIP ~**150 KB**. A modo de comparación, cada objeto `artwork` ya lleva una URL con ticket
  de bastante más de 100 B, así que un hash añade del orden de un 15–30 % al objeto. Los hashes casi no se comprimen
  con gzip porque son de alta entropía. [I, cálculo]

## 5. Recomendación (propuesta: decide el owner)

**Principal: BlurHash calculado en la ingesta, 3×3 para portadas cuadradas (22 caracteres), en una columna de
`artwork` y en el JSON.**

- Es lo que recuerda el owner y lo que usa Jellyfin, el producto más parecido a Melora [O].
- Es el ecosistema maduro en las dos puntas: Flutter con editor verificado y Python con la implementación de Wolt,
  ambos MIT.
- Del mismo hash se saca el **color medio** sin enviar otro campo.
- Encaja con la inmutabilidad del ADR-0007: se calcula una vez y no se invalida.
- **Esto es propio, no lo que hace Spotify.** No se ha podido verificar qué pinta Spotify mientras carga; lo único
  verificado es el cuadro gris con nota cuando falla.

**Alternativa: solo color medio en hex (6 caracteres).**

- Es el **patrón documentado de Apple Music** (`bgColor`) y el más cercano a lo que se intuye de Spotify.
- Coste cero en el cliente, el payload más pequeño y sin dependencias de pub.dev.
- Pierde el efecto de blur, que es justo lo que el owner pidió. En miniaturas de 48 px la diferencia apenas se ve; en
  el reproductor y el hero, sí.

**Descartadas:**

- **ThumbHash.** Es técnicamente mejor (más detalle, alfa, aspecto), pero sus paquetes de Dart y Python no están
  verificados, llevan años sin versión o tienen muy pocos usuarios. Se revisaría si aparece un paquete mantenido, o si
  se decide portarlo uno mismo (son unas 200 líneas de algoritmo, MIT).
- **LQIP inline,** por tamaño y por D-41.
- **JPEG progresivo,** porque los derivados son WebP.

**En cualquier opción:** iniciales mientras `pending`, `unavailable` o `null`; fundido de 200 ms `easeOut` solo si la
imagen no estaba en caché, y en seco con reducción de movimiento; mosaicos con los placeholders de sus componentes.

## 6. Brillo que recorre el BlurHash mientras llega la portada (añadido 2026-10-25)

Contexto: D-245 ya está decidido (BlurHash desde una miniatura de ~32×32 que se pide antes que la portada). El owner
añade: mientras el servidor descarga la portada real, el cliente pinta el BlurHash con **una línea brillante que lo
recorre de izquierda a derecha** (*shimmer*); cuando la portada está lista, el cliente la obtiene. La miniatura solo
vive en memoria y el BlurHash se guarda para siempre. Esta sección solo recoge práctica de UX y parámetros; la
arquitectura del aviso al cliente la decide otro rol.

### 6.1 ¿Usan shimmer las apps de streaming? ¿Sobre la portada o solo en esqueletos?

| App / sistema | Lo encontrado | Fuente |
|---|---|---|
| **Spotify** | En escritorio, la Home que no termina de cargar enseña **cajas grises con «la animación de carga»** donde van portada y texto. **No se ha podido leer el cuerpo del hilo**: si es shimmer, pulso u otra cosa queda **sin verificar**. | [T][37] · tipo de animación [NV] |
| Spotify | En móvil, un usuario describe filas placeholder que **alternan en bucle** entre «Loading…» y el contenido. Es un fallo, pero sirve de **antipatrón**: el estado de carga no debe volver una vez resuelto. | [T][38] |
| Spotify | Encore (su sistema de diseño) no tiene documentación pública de un componente de carga. | [NV] |
| **Netflix** | Un blog de UX describe rectángulos grises en lugar de los pósteres con **un brillo suave cada 1,5–2 s**. No es fuente de Netflix. | [T][39] |
| **YouTube / YouTube Music, Apple Music, Tidal, Deezer** | No se encontró nada sobre su placeholder animado. | [NV] |
| **Apple HIG** | «*Consider showing placeholder text, graphics, or animations as content loads, replacing these elements as content becomes available*». No concreta la forma. | [O][31] |
| **Facebook** | Creó Shimmer (iOS y Android) como «*unobtrusive loading indicator*» que se aplica **sobre cualquier vista**. Ambos repositorios están archivados (iOS en feb-2021, Android en ago-2023). | [O][28][29] |
| **Microsoft Fluent 2** | «*Skeleton screens are useful for content rendering delays*»; el shimmer de degradado sirve para «*reassure users that content is loading*». | [O][33] |
| **IBM Carbon** | Los esqueletos usan movimiento para decir que la página no está colgada; deben durar «unos pocos segundos». | [O][36] |
| **MUI** (React) | Su `Skeleton` anima por defecto con **pulso**, y tiene *wave* y sin animación como alternativas. | [T][43] |

**Conclusión honesta:** no hay ninguna prueba verificada de que una app de música haga brillar **la portada** mientras
carga. El shimmer es un patrón de **esqueletos de lista**: bloques grises con la forma del contenido. Nada de lo
encontrado permite decir «Spotify usa shimmer». Lo que pide el owner es una **variante propia** de un patrón común.

### 6.2 Brillo sobre un BlurHash, no sobre una caja gris

- **No se ha encontrado ningún precedente** de shimmer sobre un BlurHash ni sobre otro fondo de color. [NV]
- **Hallazgo técnico importante:** todo lo revisado **enmascara**, no superpone, así que **borraría el BlurHash**.
  - `shimmer` pinta un `ShaderMaskLayer` con `BlendMode.srcIn` [T][25].
  - El *cookbook* de Flutter usa `ShaderMask` con `BlendMode.srcATop`, que «*replaces any color that your child
    widget painted*» [O][24].
  - `skeletonizer` cambia las imágenes por `Bone` o `Skeleton.replace` [T][26].
  - Facebook Android, en modo alfa, **atenúa el contenido** al 30 % (`baseColor = 0x4cffffff`) y lo devuelve al 100 %
    al paso de la banda [O][28]. Sobre un BlurHash, eso parecería una portada **deshabilitada o rota**, que es justo
    lo que R7 prohíbe.
- **Propuesta [I, propia]:** una **banda translúcida pintada encima** del BlurHash (un `CustomPainter` o una capa más
  en el `Stack` de `ArtworkImage`), que **solo aclare** y nunca sustituya:
  - color: blanco con alfa de **~0,20–0,30** en el pico, que cae a 0 en los bordes;
  - mezcla: `BlendMode.plus` o `screen`. Las dos solo suben la luminancia; `screen` satura menos en colores claros;
  - **portadas claras:** con el color medio, que ya viene en el DC del BlurHash (§2), si su luminancia es alta
    (≳ 0,7) el blanco no se ve. En ese caso conviene una banda **oscura** de alfa ~0,08–0,12 con `multiply`. Esto
    hay que **validarlo a ojo** con portadas reales (la de AC/DC, la de Avantasia…);
  - ancho y ángulo: lo mismo que el *cookbook* y Facebook (§6.3).
- **«No depender solo del color»:** la señal de carga es el **movimiento**, no un tono. Con movimiento reducido se
  aplica §6.4.

### 6.3 Parámetros

**Lo que hacen las referencias:**

| Parámetro | Referencias |
|---|---|
| Periodo | Facebook Android `animationDuration = 1000` ms, `repeatDelay = 0` [O][28] · Facebook iOS: velocidad de **230 pt/s** y **0,4 s de pausa** entre pasadas [O][29] · *cookbook* `period: 1000 ms` [O][24] · `shimmer` **1500 ms** [T][25] · Netflix según terceros, 1,5–2 s [T][39] |
| Curva | Lineal en todas (`repeat()` / `ValueAnimator.RESTART`) [O][24][28] |
| Ángulo | Facebook `tilt = 20°` [O][28] · *cookbook* `Alignment(-1,-0.3)` → `(1,0.3)`, unos 17° [O][24] |
| Ancho de la banda | *cookbook*: paradas `0.1 / 0.3 / 0.4`, una banda de ~30 % del área [O][24] · Facebook `dropoff = 0.5` [O][28] |
| Dirección | Facebook y `shimmer`: izquierda a derecha por defecto, con `rtl` como opción [O][28][T][25]. Ninguno la invierte solo según el idioma. |

**Propuesta [I, propia]:**

- Pasada de **1200 ms lineal** y **400 ms de pausa** (ciclo de 1,6 s). La pausa hace que se lea como «una línea que
  pasa» y no como un brillo constante. El ritmo queda entre el de Facebook y el de Netflix.
- Banda de unos **25–30 % del ancho**, con ángulo de **~20°**.
- **RTL:** invertir según `Directionality.of(context)`. El sentido de lectura es el sentido del progreso, y los
  paquetes ya tienen la opción `rtl`. [I]

**Retardo antes de mostrarlo y tiempo mínimo:**

| Fuente | Valor |
|---|---|
| Android `ContentLoadingProgressBar` | espera **500 ms** antes de mostrarse y, si se muestra, dura **500 ms** como mínimo «*to avoid "flashes" in the UI*» [O][32] |
| Fluent 2 | «*If the wait is less than one second, don't show an indicator*» [O][33] |
| Learning Equality | **300 ms** de retardo y **400 ms** mínimos visible [T][34] |
| Sistema de diseño del Gobierno húngaro | no usar esqueleto en cargas de **menos de ~200 ms** [T][35] |
| Material 3 | No se encontró que documente un retardo de aparición [NV] |
| NN/g | **No se encontró nada primario**; solo citas de segunda mano [NV] |

**Propuesta [I, propia]:** el BlurHash se pinta **al instante**, porque no es una animación. El brillo se activa a los
**300 ms** si la portada no ha llegado. Si `wasSynchronouslyLoaded` (§3), no hay ni brillo ni fundido.

**Tiempo mínimo visible: decisión del owner.** El tiempo mínimo de `ContentLoadingProgressBar` protege una barra de
progreso, que es lo único que hay en pantalla; aquí lo que llega **es el contenido**, y retenerlo para terminar una
animación es retrasar la portada. Opciones:
- (a) **sin mínimo (recomendada):** la portada aparece en cuanto llega, con su fundido de 200 ms, que ya tapa una
  banda cortada a mitad de pasada;
- (b) **400 ms mínimos**, como Learning Equality: evita el destello de brillo, a cambio de retener la portada como
  mucho 400 ms.

**Cuándo parar (para no brillar para siempre):**

- **Con fetch-through** (ADR-0007 §10): el tope de 3 s acaba en la imagen o en `404 + Retry-After`. Si llega el
  `404`, el brillo **se apaga** y queda el **BlurHash quieto**. El reintento posterior no vuelve a encender el brillo:
  la imagen aparecerá con su fundido cuando llegue.
- **Sin fetch-through** (fila `pending` esperando el aviso, §6.6): apagarlo a los **5 s como máximo** desde que
  aparece. [I]
- **`failed` o `permanently_unavailable`:** BlurHash quieto si existe y, si no, **iniciales**. Nunca un icono de
  error en la portada: la falta de portada es un estado normal (ADR-0007 §10.5).
- **Por qué 5 s:** WCAG 2.2.2 se aplica a lo que se mueve, empieza solo, dura **más de 5 s** y se presenta **junto a
  otro contenido** [O][30]. Una lista con portadas brillando **está** junto a otro contenido, así que la excepción de
  precarga (nota 4, «*if interaction cannot occur during that phase*») **no la cubre**. Parar antes de 5 s (técnica
  G11) lo hace conforme sin añadir un botón de pausa.

### 6.4 Accesibilidad

- **Movimiento reducido.** Con `MediaQuery.disableAnimationsOf` **o** `AccessibilityFeatures.reduceMotion` (este último
  **solo existe en iOS** [O][42], por eso R11 exige los dos), **no hay brillo ni pulso**: queda el **BlurHash quieto**.
  Es lo que hacen todos los sistemas consultados (Volvo, OutSystems, Toyota): caer a un relleno estático. Ninguno
  propone un pulso lento como alternativa [T][40]. Toyota, además, describe el pulso como la opción tranquila y el
  shimmer como «*the most familiar pattern, but the busiest*» [T][40].
- **Tensión con R7 y R11 de la guía, para que la decida el owner.** Con movimiento reducido, «cargando», «el
  fetch-through agotó los 3 s» y «falló» se ven **igual**: el BlurHash quieto. Eso choca con R7 («una espera nunca se
  parece a un fallo») y con R11 («debe quedar un estado quieto que siga diciendo qué pasa, con su texto»). Y deja sin
  cumplir para esos usuarios el objetivo del owner: *que entiendan que está cargando*.
  - Defensa [I]: la falta de portada es **un estado normal** y no un fallo (ADR-0007 §10.5); la portada **no es una
    acción del usuario que espera**; y un texto por portada en una lista de 50 sería ruido. El título de la fila
    sigue ahí.
  - Opciones: (a) aceptarlo como **excepción explícita** en la guía para placeholders de imagen (recomendada); (b) en
    la portada grande (reproductor, hero), y solo ahí, un indicador quieto con texto, «Cargando portada».
- **WCAG 2.2.2:** cubierto por el tope de 5 s (§6.3).
- **Lector de pantalla:** la banda es decorativa, así que va con `ExcludeSemantics`, y **no se anuncia nada por
  fila**. Cincuenta «cargando» seguidos serían inutilizables, y el consenso web es `aria-hidden` en las formas del
  esqueleto [T][40]. La portada conserva la etiqueta que ya tenga, y su llegada **no se anuncia**. Si algún día hace
  falta, el patrón es **un solo** estado para el contenedor (`role="status"` en Fluent [O][33]; en Flutter, un
  `liveRegion` en el contenedor, no en cada celda). [I]

### 6.5 Rendimiento con 20–50 brillos a la vez en Flutter

- **Un solo reloj para toda la lista**, de modo que las bandas avancen sincronizadas como una superficie. Así lo
  hacen el *cookbook* (un `AnimationController` en el ancestro `Shimmer`, cada celda calcula su desfase con
  `localToGlobal` [O][24]), el consejo de `shimmer` («un `Shimmer` para la lista, no uno por fila») [T][25] y el
  `ShimmerScope` de `skeleton_shimmer` [T][27].
- Solo repintan las celdas que siguen cargando (en el *cookbook*, `isLoading`). Cada portada va en su propio
  `RepaintBoundary`, para que el repintado de la banda no arrastre la fila entera. Las celdas fuera de pantalla no se
  construyen (`ListView.builder`), y el reloj se para cuando no queda ninguna cargando. [I]
- **Paquetes (comprobados el 2026-10-25):**

| Paquete | Versión | Licencia / editor | Encaje |
|---|---|---|---|
| `shimmer` | **4.0.0** (hace ~2 meses), 5,46 k likes | BSD-3, hunghd.dev verificado | 4.0.0 pide **Flutter ≥ 3.44 y Dart ^3.12** [T][25]. El SDK instalado es **Flutter 3.41.7** (medido en `MeloraClient/.dart_tool/version`), así que **hoy solo resolvería la 3.0.0**. El motivo de fondo para no usarlo es otro: su `srcIn` borra el BlurHash |
| `skeletonizer` | 3.0.0 (hace ~44 días), 2,37 k likes | MIT, codeness.ly verificado | Esqueleto de widgets completos; las imágenes se sustituyen. No sirve para pintar encima [T][26] |
| `skeleton_shimmer` | 1.2.2, **0 likes, 165 descargas** | MIT | Tiene `ShimmerScope` y respeta `disableAnimations`, pero está sin adopción. No recomendable [T][27] |

- **Recomendación [I, propia]:** **escribirlo en casa**, en unas 50 líneas: un ancestro con un controlador
  compartido, más un `CustomPainter` con un `LinearGradient` y `BlendMode.plus`/`screen` sobre el BlurHash. Se toma
  la estructura del *cookbook*, pero no su modo de mezcla. Así no entra ninguna dependencia nueva, y la reducción de
  movimiento queda en el mismo sitio donde la guía ya la exige. Un shader de fragmento no aporta nada para una banda
  lineal.

### 6.6 Cómo se entera el cliente de que la portada ya está (solo UX)

- La transición es **en el sitio**: el BlurHash queda debajo y la portada aparece encima con el fundido de **200 ms**
  de §3 (en seco con movimiento reducido). **Sin aviso aparte ni toast**: el cambio visible es la confirmación (guía,
  punto 2).
- **Una vez resuelta, la portada no vuelve a cargar.** El bucle que se describe en Spotify (§6.1, [38]) es justo lo
  que hay que evitar. Esto incluye no volver a encender el brillo al renovarse el ticket de la URL (riesgo de §3.5).
- **Sin sondeo por imagen** visto desde el usuario: que la portada aparezca **cuando aparezca**, sin brillos que se
  reenciendan en cada reintento. Si la imagen llega después de que el brillo se apagase (§6.3), aparece con su
  fundido igualmente.
- Si el aviso llega por el canal en tiempo real (m19) o por la siguiente lectura (ADR-0009), para el usuario es lo
  mismo. Esa decisión no es de UX.

### 6.7 Resumen de lo que se propone (todo propio salvo donde se cita)

BlurHash al instante → brillo a los 300 ms si no hay imagen → pasada lineal de 1200 ms + 400 ms de pausa, banda de
~25–30 % a ~20°, blanco con alfa de 0,2–0,3 en `plus`/`screen` (banda oscura en portadas claras), invertida en RTL,
un reloj para toda la lista → se apaga cuando llega la imagen, con el `404` del fetch-through o a los 5 s como
máximo → BlurHash quieto. Con movimiento reducido no hay brillo. Nada se anuncia por fila. Se escribe en casa, sin
dependencia. Quedan dos decisiones para el owner: el tiempo mínimo visible (§6.3) y la excepción de R7/R11 con
movimiento reducido (§6.4).

## Fuentes

1. [T] https://community.spotify.com/t5/Content-Questions/My-Spotify-playlist-covers-thumbnails-are-not-showing-up/m-p/6973597/highlight/true
2. [T] https://community.spotify.com/t5/Desktop-Mac/album-and-playlist-covers-not-showing-loading-on-desktop-web-app/m-p/6182647/highlight/true
3. [T] https://community.spotify.com/t5/iOS-iPhone-iPad/Local-File-Album-Art-Not-Appearing/td-p/4420112
4. [T] https://spotifyscraper.readthedocs.io/en/latest/guides/visual/
5. [T] https://spicetify.app/docs/development/api-wrapper/functions/color-extractor
6. [O] https://developer.apple.com/documentation/applemusicapi/artwork (leído en su JSON: `https://developer.apple.com/tutorials/data/documentation/applemusicapi/artwork.json`)
7. [T] https://tidalapi.netlify.com · https://minim.readthedocs.io/en/latest/api/minim.tidal.API.html
8. [O] https://typescript-sdk.jellyfin.org/interfaces/generated-client.BaseItemDtoImageBlurHashes.html
9. [O] https://git.sudo.is/mirrors/jellyfin/src/branch/master/MediaBrowser.Controller/Entities/ItemImageInfo.cs (espejo del repositorio oficial)
10. [O] https://github.com/woltapp/blurhash
11. [O] https://evanw.github.io/thumbhash/
12. [O] https://github.com/evanw/thumbhash
13. [T] https://pypi.org/project/thumbhash-py/
14. [T] https://pub.dev/packages/fast_thumbhash
15. [T] https://pub.dev/packages/flutter_blurhash
16. [T] https://pub.dev/packages/thumbhash
17. [T] https://pub.dev/packages/flutter_thumbhash
18. [T] https://pypi.org/project/blurhash-python/
19. [T] https://pypi.org/project/blurhash/
20. [O] https://api.flutter.dev/flutter/widgets/FadeInImage/FadeInImage.html
21. [O] https://api.flutter.dev/flutter/material/Durations-class.html
22. [O] https://api.flutter.dev/flutter/widgets/ImageFrameBuilder.html
23. [T] https://deezer-python.readthedocs.io/en/latest/api_reference/resources/album.html
24. [O] https://docs.flutter.dev/cookbook/effects/shimmer-loading
25. [T] https://pub.dev/packages/shimmer · https://pub.dev/packages/shimmer/changelog
26. [T] https://pub.dev/packages/skeletonizer
27. [T] https://pub.dev/packages/skeleton_shimmer
28. [O] https://github.com/facebookarchive/shimmer-android (archivado el 2023-08-01); valores por defecto leídos en `shimmer/src/main/java/com/facebook/shimmer/Shimmer.java`
29. [O] https://github.com/facebookarchive/Shimmer (archivado el 2021-02-03); valores por defecto leídos en `FBShimmering/FBShimmering.h`
30. [O] https://www.w3.org/WAI/WCAG22/Understanding/pause-stop-hide.html
31. [O] https://developer.apple.com/design/human-interface-guidelines/loading (leído en su JSON: `https://developer.apple.com/tutorials/data/design/human-interface-guidelines/loading.json`)
32. [O] https://developer.android.com/reference/androidx/core/widget/ContentLoadingProgressBar (constantes leídas en el código fuente de AndroidX, `core/core/src/main/java/androidx/core/widget/ContentLoadingProgressBar.java`)
33. [O] https://fluent2.microsoft.design/wait-ux
34. [T] https://design-system.learningequality.org/loaders
35. [T] https://services.gov.hu/design-system-dev/webcomponents/skeleton
36. [O] https://carbondesignsystem.com/patterns/loading-pattern · https://v9.carbondesignsystem.com/patterns/loading/
37. [T] https://community.spotify.com/t5/Desktop-Windows/BUG-Spotify-Home-Page-no-loading/m-p/5820980/highlight/true (el cuerpo no se pudo leer; el dato sale del resumen del buscador)
38. [T] https://community.spotify.com/t5/Android/Playlist-not-loading/m-p/4586142/highlight/true (atribución del hilo inferida del resumen del buscador; no se ha leído)
39. [T] https://clay.global/blog/skeleton-screen
40. [T] https://designsystem.volvocars.com/web/components/skeleton/ · https://www.outsystems.com/forge/component-documentation/25053/skeletonloader-o11 · https://dx-playbook.toyota-europe.com/cds/components/skeleton/
41. [T] https://uxdesign.cc/what-you-should-know-about-skeleton-screens-a820c45a571a (estudio de Viget de 2017: el esqueleto no mejoró la espera percibida; no se cita en el texto, pero matiza el beneficio)
42. [O] https://api.flutter.dev/flutter/dart-ui/AccessibilityFeatures/reduceMotion.html
43. [T] https://mintlify.com/mui/material-ui/components/skeleton
