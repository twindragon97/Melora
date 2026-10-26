# ADR-0030 — Dependencias del cliente para las carátulas (M27, A2b)

- Estado: **aceptado por el owner** (2026-10-26, D-249). Con la aceptación, la caché de carátulas **se borra al cerrar sesión** (la propuesta del §2; el owner aceptó la recomendación).
- Pieza: A2b de `docs/specifications/m27-artwork.md` (§3.3, §3.4, §3.6; tabla de piezas, fila A2b).
  Bloquea C4 y C3, y con ellas todo el cableado del cliente de M27.
- Número: se reserva el **0029 para el ADR del servidor (A2a)**, que se escribe a la vez; al redactar
  este no existía aún ningún `0029-*`. Si A2a acaba con otro número, este no cambia.

## Contexto

M27 trae carátulas reales al cliente. El cliente necesita tres cosas que hoy no tiene:

1. **Decodificar BlurHash** (C4): a 32 × 32 y guardado en memoria por la cadena (§3.4). Además el
   brillo (C6) necesita el **color medio** del BlurHash para elegir banda clara u oscura (luminancia
   > 0,7, §3.6).
2. **Una caché de imagen en disco cuya clave sea `(artwork_id, perfil)` y nunca la URL** (C3, D-245).
   La URL lleva un `?ticket=` que se renueva (C2b, §1.8); una caché por URL volvería a descargar cada
   portada en cada renovación y volvería a encender el brillo. Es además la mutación de C-IT («clave de
   caché por URL»). El mismo `ImageProvider` hace la petición, así que tiene que leer el `Retry-After`
   del `404 artwork.pending` y del `429` (C3, C7), distinguir `artwork.pending` de
   `artwork.unavailable` por el código del cuerpo (§1.7), y sacar como mucho 6 peticiones a la vez y
   en serie por carátula (§3.6).
3. **El brillo** (C6).

Hechos comprobados en esta máquina (Flutter 3.41.7, Dart 3.11.5; `MeloraClient/pubspec.yaml`,
`MeloraClient/.dart_tool/package_config.json`, caché de pub en
`C:\Users\Joel\AppData\Local\Pub\Cache\hosted\pub.dev`):

- El cliente ya usa `dio` 5.x para toda la red (ADR-0016). `path_provider` **2.1.6** y
  `path_provider_windows` **2.3.0** ya están resueltos como transitivas. `sqflite` **no** está en el
  grafo del cliente.
- `cached_network_image` **3.4.1** (sdk `^3.0.0`, flutter `>=3.10.0`) y `flutter_cache_manager`
  **3.4.2** (sdk `>=3.8.0 <4.0.0`, declara `android` y `windows`) están en la caché de pub; las dos
  restricciones encajan con el SDK instalado. Son de Baseflow y las dos con licencia **MIT** (leída en
  sus `LICENSE`).
- Leído en las fuentes de `flutter_cache_manager-3.4.2`:
  - un estado que no sea 200/304 se convierte en `HttpExceptionWithStatus(statusCode, mensaje)`
    (`lib/src/web/web_helper.dart:136-141`, clase en `:241-245`): **se pierden las cabeceras y el
    cuerpo**, o sea el `Retry-After` y el código `artwork.pending`/`artwork.unavailable`;
  - un `404` con fichero ya en caché **borra** la entrada (`lib/src/cache_manager.dart:168-175`);
  - el tope es por **número de objetos** y por **antigüedad** (`maxNrOfCacheObjects` 200,
    `stalePeriod` 30 días, `lib/src/config/_config_io.dart:14-15`), **no por bytes**;
  - el registro guarda la **URL** de cada entrada (`web_helper.dart:98-105`), es decir el ticket, y
    el registro en modo detallado la escribe (`:60-63`);
  - en Android/iOS/macOS usa `sqflite`, y en el resto un repositorio JSON
    (`_config_io.dart:39-42`): dos caminos distintos para nuestras dos shells;
  - descarga con `package:http`, no con nuestro `dio`.
- `CachedNetworkImageProvider` compara por `cacheKey ?? url` (`cached_network_image-3.4.1`,
  `lib/src/image_provider/cached_network_image_provider.dart:176-187`): prueba de que la idea de una
  clave independiente de la URL es la correcta, también para la `ImageCache` en memoria.
- **No verificable desde aquí:** `flutter_blurhash` no está en la caché de pub y este encargo no tiene
  acceso a la red, así que su versión actual, su licencia, su API y su sello de editor verificado **no
  se han comprobado**. Tampoco se ha comprobado en pub.dev si hay versiones de Baseflow posteriores a
  las locales. La decisión de abajo no depende de esos datos.

## Decisión

### 1. BlurHash: decodificador propio, sin paquete

- Un decodificador en Dart puro (~60 líneas) en `lib/ui/blurhash_image.dart` (C4): cadena → RGBA
  32 × 32 → `ui.decodeImageFromPixels`, con caché en memoria por la cadena.
- **Por qué:** el algoritmo es público y corto, la salida está fijada por la especificación (32 × 32,
  en memoria), y al ser Dart puro funciona igual en Windows y Android sin canal de plataforma. Eso
  quita la única ventaja de un paquete. Además expone el **componente DC** (el color medio) que el
  brillo necesita, sin una segunda decodificación.
- **Pruebas exigidas a C4:** vectores de referencia de la especificación de BlurHash (cadena → color
  medio y píxeles de muestra), cadena inválida (longitud, carácter fuera del alfabeto base83, número de
  componentes) que **devuelve nulo y no lanza**, y tope de componentes 9 × 9. Una cadena del servidor
  es entrada no confiable: se valida antes de reservar memoria.

### 2. Caché de imagen: `ImageProvider` propio con caché en disco pequeña, sin paquete nuevo

- `ArtworkImageProvider` (C3, `lib/ui/artwork_provider.dart`):
  - `==`/`hashCode` sobre **`(artworkId, profile, scale)`**; la URL es un dato de la petición, no de la
    identidad.
  - Pide los bytes con el `dio` del cliente (ADR-0016). Lee `Retry-After` y el código del cuerpo del
    `404`/`429` y los entrega a C7 como resultado tipado (pendiente con espera, no disponible,
    limitado), no como excepción genérica.
  - Un limitador propio: **6 a la vez** y **en serie por `artwork_id`** (§3.6), con deduplicación de
    peticiones en curso por clave.
- Caché en disco:
  - Directorio `getApplicationCacheDirectory()/artwork/` (`path_provider`).
  - Nombre de fichero `<artwork_id>-<perfil>`. Antes de construir la ruta, `artwork_id` se valida como
    UUID y el perfil contra el conjunto cerrado de `/api/v1/server` (§2.4); si no, no se toca disco.
  - **Nunca se guarda la URL ni el ticket**: ni en el nombre ni en metadatos ni en registros.
  - Escritura atómica (fichero temporal y renombrado), para que un cierre a mitad no deje una imagen
    truncada.
  - **Tope: 200 MiB**, desalojo LRU por fecha de último uso, comprobado al arrancar y tras cada
    escritura. **Cifra propia**, no de la especificación: con los topes del servidor (2 MiB por
    portada, 64 KiB por miniatura) da para un mínimo de ~100 portadas grandes y, en la práctica, varios
    miles de mezcla habitual. Se revisa con la medición del owner (disparadores).
  - Se ignora `max-age` del servidor para la vigencia de los **bytes**: `max-age` sigue la vida del
    ticket (§1.7), no la de la imagen, que es inmutable por `ETag` `"<content_hash>-<perfil>"`. Se
    guarda el `ETag` junto al fichero para poder revalidar con `If-None-Match` si algún día hace falta;
    M27 no lo exige.
  - Un `404 artwork.pending`/`unavailable` **no** borra una entrada que ya esté en disco.
  - **Propuesta propia, a confirmar por el owner:** al cerrar sesión se vacía la caché de carátulas.
    Las imágenes no son privadas, pero el conjunto de lo cacheado sí revela qué miró un usuario en un
    dispositivo compartido.
- **Dependencias:** `path_provider` pasa de transitiva a **directa** (`^2.1.6`, ya resuelta en el lock;
  BSD-3-Clause, paquete de flutter.dev), igual que hizo ADR-0026 con `win32`. No entra código nuevo de
  terceros.

### 3. El brillo es propio

El brillo (C6, `ShimmerScope` y `lib/ui/artwork_shimmer.dart`) se escribe a mano, ~50 líneas, con los
parámetros de §3.6 y de la investigación §6.3-§6.5. **No se añade ningún paquete de tipo `shimmer`**:
el reloj único por lista, la inversión en RTL, el apagado por evento o a los 5 s y la parada con
`disableAnimations` **y** `reduceMotion` son requisitos propios que un paquete genérico no cubre.

### Resumen

| Necesidad | Decisión | Dependencia nueva |
|---|---|---|
| BlurHash (C4) | decodificador propio | ninguna |
| Caché de imagen (C3) | `ImageProvider` propio + disco con tope en bytes | `path_provider ^2.1.6` como directa (ya transitiva) |
| Brillo (C6) | propio | ninguna |

## Alternativas descartadas

- **`flutter_blurhash`.** Si es Dart puro, como cabe esperar, funcionaría en las dos shells, pero no
  aporta nada que no sean ~60 líneas, sus datos actuales no se han podido verificar en este encargo, y
  no consta que exponga el color medio que necesita el brillo. Se descarta por motivo, no por gusto:
  si el decodificador propio fallara un vector de referencia, sería la primera alternativa.
- **`cached_network_image` 3.4.1 con `cacheKey` + `flutter_cache_manager` 3.4.2.** La clave sí se
  podría fijar con `cacheKey`, pero:
  - pierde `Retry-After` y el código del cuerpo en los errores (`web_helper.dart:136-141`), que son la
    base de C7; arreglarlo exige sustituir su `FileService` **y** su manejo de errores, que es casi
    todo lo que el paquete ahorraba;
  - borra la entrada en disco ante un `404` (`cache_manager.dart:168-175`), y en M27 un `404` puede
    ser `pending` transitorio;
  - persiste la URL con el ticket en su registro (`web_helper.dart:98-105`) y la escribe en el log
    detallado, contra la regla de redactar `ticket=` (§1.7) y la de no guardar secretos;
  - el tope es por número de objetos, no por bytes;
  - mete `sqflite` (plugin nativo nuevo en Android), `rxdart`, `uuid` y `octo_image`, con un camino de
    almacenamiento distinto en cada shell, y un segundo cliente HTTP al lado de `dio`.
- **Sólo la `ImageCache` de Flutter en memoria, sin disco.** Simple, pero cada arranque volvería a
  descargar todo y a encender el brillo; contradice el objetivo de D-245.

## Consecuencias

- C3 asume el coste de la caché en disco: escritura atómica, desalojo y sus pruebas (clave
  independiente de la URL, tope, fichero truncado, id no UUID que no toca disco). Es aproximadamente el
  tamaño de la propia C3; si no cabe en un encargo, se trocea en «provider y limitador» y «disco y
  desalojo» (regla de una pieza por encargo).
- C4 asume los vectores de referencia del BlurHash.
- El cliente sigue con un solo cliente HTTP (`dio`), así que la redacción de `ticket=` en los registros
  y la configuración TLS son las mismas que para el resto de la red.
- `pubspec.yaml` sólo cambia en una línea (`path_provider`), y lo hace la pieza C3, no este ADR.

## Disparadores de revisión

- Un salto de Flutter que cambie la API de `ImageProvider`/`ImageCache` (`loadImage`, `obtainKey`).
- La medición del owner muestra que la caché pasa de 200 MiB, o desaloja tanto que el brillo vuelve a
  aparecer en pantallas ya vistas.
- Una versión de `flutter_cache_manager` que exponga cabeceras y cuerpo en los errores y no persista la
  URL: se reevalúa la alternativa.
- El decodificador propio falla un vector de referencia o resulta lento en listas largas (medido, no
  supuesto): se reevalúa `flutter_blurhash`, verificando antes versión, licencia y editor.
- Cambia el conjunto de perfiles de §2.4, o la ruta de bytes deja de responder `404` con código en el
  cuerpo.
- Aparece una tercera shell (web, iOS) donde `getApplicationCacheDirectory` o el disco no se comporten
  igual.
