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
