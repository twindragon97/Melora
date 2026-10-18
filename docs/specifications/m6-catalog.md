# M6 — Catálogo: artista, álbum, pista

Fecha: 2026-09-28 · Estado: **COMPLETO** · **APROBADO por el owner el
2026-09-30** · §9 respondido por él el 2026-09-28 (D-98, D-99,
D-100) · revisión de código y auditoría de seguridad cerradas: §11, §12 y §13

Formato de `docs/implementation-plan.md` §9, igual que `m2-handshake.md`,
`m3-login.md`, `m4-sessions.md` y `m5-bootstrap-permissions.md`.

M6 es el milestone en el que el servidor deja de no tener contenido. Es la
primera vez que el cliente pinta **datos del servidor** en una pantalla de
música, y por eso es también la primera vez que se puede comprobar si el
contrato de catálogo de ADR-0011 §8 y §10 aguanta contra una pantalla real.

---

## 0. De dónde parte M6

M5 quedó aprobado el 2026-09-28. Estado verificado en el árbol el 2026-09-28:

- **No existe ninguna tabla de catálogo.** Las migraciones llegan a `0005` y
  cubren extensiones, identidad, Owner único, sesiones y permisos. No hay
  `artist`, `album`, `track`, `album_track`, `track_artist`, `artwork`,
  `audio_asset` ni `track_asset`.
- **No existe el módulo `catalog/`.** El servidor tiene `identity/`, `data/`,
  `platform/`, `worker/`, `entrypoints/` e `interfaces/http/`.
- **No existe el concepto de entorno.** `Settings` no tiene ningún campo de
  entorno ni hay `MELORA_ENVIRONMENT`. La guarda 1 del plan
  (`implementation-plan.md` §8: "si el entorno declarado no es `development`,
  el comando se niega a ejecutarse") **no se puede implementar hoy**: M6 tiene
  que introducir el concepto.
- **El cliente tiene el catálogo entero simulado**: `lib/mock/mock_catalog.dart`
  → 814 líneas, consumidas por home, biblioteca, búsqueda, detalle
  (artista/álbum/playlist), descargas, sidebar y el panel de administración.
- Los modelos de dominio del cliente ya existen y son razonables
  (`domain/artist.dart`, `album.dart`, `track.dart`, `track_list.dart`), pero
  llevan **campos privados mezclados con el catálogo compartido**
  (`isFollowedByUser`, `isSavedByUser`, `isLiked`), que el propio
  `mock_catalog.dart` documenta como hueco conocido de M0.
- **No hay ninguna ruta de catálogo** ni un repositorio de catálogo en
  `lib/data/api/`.

### 0.1 Lo que ya está decidido y M6 no vuelve a decidir

M6 llega con una cantidad inusual de contrato ya escrito. **Nada de esto se
rediscute**:

| Qué | Dónde |
|---|---|
| Los tres planos separados (identidad lógica / asset / metadata externa) | ADR-0001 §1 |
| El modelo canónico completo, campo por campo | ADR-0001 §2 |
| `VariantDescriptor` y `variant_key` | ADR-0001 §3 |
| `availability` compartida: `metadata_only` · `available` · `unavailable`, derivada solo de assets | ADR-0001 §7, ADR-0011 §8 |
| La forma del recurso `track` | ADR-0011 §8 |
| `TrackListItem`, `track_list`, `download_summary`, `available_actions[]` | ADR-0011 §10 |
| Paginación por cursor opaco, sin totales globales | ADR-0011 §3 |
| Las páginas de artista y álbum muestran discografía y distinguen qué tiene audio | D-08 |
| La fuente de metadatos de v1 es YouTube Music, y **lo que no dé de forma fiable se elimina, no se inventa** | D-32 |
| La biblioteca es privada; el catálogo no es la biblioteca | D-03 |
| Cómo se prueba el catálogo antes de que exista la búsqueda, y las cuatro guardas de la semilla | `implementation-plan.md` §8 |

---

## 1. Qué es M6

Cuatro cosas:

1. **Esquema de catálogo real**: artista, álbum, pista, sus dos relaciones y la
   variante, más las tablas de medios de las que **se deriva** la
   disponibilidad.
2. **Tres endpoints de navegación** —listar artistas, ver un artista con sus
   álbumes, ver un álbum con sus pistas—, con la forma exacta del contrato ya
   fijado, incluido `TrackListItem`.
3. **`melora seed --demo-catalog`** y su inverso, con las cuatro guardas del
   plan y las cinco propiedades exigidas.
4. **En el cliente, la primera pantalla con datos del servidor**: una entrada
   **Catálogo** en Biblioteca que lleva a artista → álbum → lista de pistas.

### 1.1 Qué **no** es M6, dicho explícitamente

- **No es búsqueda.** M7. Los endpoints de M6 son lectura pura: sin texto de
  consulta, sin ranking, sin proveedor.
- **No es matching.** M11. M6 no parsea títulos, no puntúa candidatos y no
  consulta YouTube Music. El `VariantDescriptor` de cada pista sembrada es
  **explícito en la semilla**, no inferido.
- **No es descarga.** M13. No hay `POST` de descarga, no hay jobs y no hay
  audio. Toda pista del catálogo de M6 está **sin audio**.
- **No es biblioteca privada.** M8. No hay likes, ni guardados, ni follows, ni
  historial.
- **No es el proveedor de metadatos.** M6 no ingiere nada de YouTube Music: el
  único productor de filas de catálogo es la semilla de desarrollo.
- **No retira los mocks del cliente**, salvo en el camino nuevo (§6.4).

---

## 2. Esquema: migración `0006`

Tablas nuevas, con los campos de ADR-0001 §2. Todos los identificadores
expuestos son UUID opacos (ADR-0004 §6: nada secuencial que revele el tamaño
del catálogo, D-23).

### 2.1 Catálogo

| Tabla | Contenido |
|---|---|
| `artist` | `id`, `name`, `name_normalized`, `disambiguation?`, `normalizer_version`, `created_at` |
| `album` | `id`, `title`, `title_normalized`, `primary_artist_id`, `release_date?`, `release_type`, `edition`, `total_tracks?`, `normalizer_version`, `created_at` |
| `track` | `id`, `title`, `title_normalized`, `primary_artist_id`, `duration_ms_canonical`, `isrc` (**siempre `NULL` en v1**, ADR-0001 §5 R1), `version_type`, `explicitness`, `version_label`, `remaster_year?`, `is_official_audio`, `variant_key`, `normalizer_version`, `merged_into_id?`, `created_at` |
| `album_track` | `album_id`, `track_id`, `disc_no`, `track_no` — **N:M deliberado** (ADR-0001 §2) |
| `track_artist` | `track_id`, `artist_id`, `role` ∈ `primary`/`featured`/`remixer`/`performer`, `position` |

`release_type` ∈ `album`/`single`/`ep`/`compilation`. `edition` ∈
`standard`/`deluxe`/`remaster`/…

**Sin `artwork` ni `artwork_id` (D-98).** No hay tabla de carátulas ni claves
ajenas hacia ella: una tabla vacía sin productor y tres columnas que nadie
rellena son peor que la migración de tres líneas que hará falta el día que las
imágenes entren. El campo `artwork` del contrato viaja a `null`.

**`variant_key` se calcula exactamente como ADR-0001 §3**:
`sha1(version_type + "|" + normalize(version_label) + "|" + explicitness + "|" + remaster_year)`.
Es parte pública del contrato y clave de convergencia de las descargas
(ADR-0011 §8), así que su valor **no puede cambiar nunca** para la misma
variante. Se implementa una vez, con vectores de prueba fijos.

### 2.2 Normalización: solo la parte determinista que M6 necesita

`title_normalized` y `name_normalized` se calculan con **el paso 1 y el paso 5
de ADR-0001 §4**: NFKC, minúsculas, colapso de espacios, comillas y guiones
unificados. Se guarda `normalizer_version = 1`.

**Lo que M6 deliberadamente no hace**: extraer variantes del título, separar
`feat.`, aplicar el léxico negativo ni generar `title_tokens`. Todo eso es
matching (M11) y **subirá `normalizer_version`**, que es exactamente para lo
que ese campo existe. Media normalización repartida en dos módulos sería la
forma más rápida de acabar con dos implementaciones divergentes.

### 2.2.1 AT-8: `variant_key` no puede seguir al normalizador vigente

Encontrado revisando el primer bloque de M6, y es la trampa más silenciosa de
este milestone. La fórmula de ADR-0001 §3 aplica `normalize` a `version_label`,
así que la implementación obvia es llamar a `normalize_title`. Pero
`normalize_title` **va a cambiar en M11**, y `variant_key` **no puede cambiar
nunca**: el día que M11 añada la extracción de variante, todas las claves ya
emitidas para las etiquetas afectadas cambiarían, la misma grabación tendría dos
identidades de variante y dos jobs que no convergen — sin error, sin aviso, y
sin ninguna razón para que una prueba de M11 mirase aquí.

Por eso la normalización se publica en **dos nombres**: `normalize_v1`,
congelada para siempre, y `normalize_title`/`normalize_name`, que apuntan a la
versión vigente. `variant_key` usa la congelada, y **AT-8** lo comprueba por
análisis estático del propio fichero.

Estática, y no de comportamiento, por un motivo que merece quedar escrito: el
primer intento sustituía `normalize_title` en tiempo de ejecución y comprobaba
que la clave no se movía. **Pasaba igual con el acoplamiento puesto**, porque
`variant.py` importa el nombre a su propio espacio de módulo y sustituir el
atributo del módulo de origen no toca la referencia ya copiada. Era la séptima
comprobación ciega del proyecto, y esta vez la escribí yo, en la misma sesión en
que cerré el milestone cuya lección era justo esa. Las dos versiones de AT-8 se
ejecutaron contra el código acoplado: la de comportamiento aprobaba, la estática
falla con el mensaje correcto.

Decidido también aquí, porque dentro de una clave congelada no se puede decidir
después: el plegado de caja es **`casefold`**, no `lower` (es lo que usa el
baseline al que ADR-0001 §4 se compara, `matching-baseline.md` §2.1, y es la
diferencia entre que "Straße" y "Strasse" sean la misma variante o dos).

### 2.3 Medios: las tablas existen y se quedan vacías

`audio_asset` y `track_asset` con los campos de ADR-0001 §2.

**Por qué se crean en M6 si no hay audio.** Porque `track.availability` es
**derivada de ellas** (ADR-0001 §7). La alternativa —devolver
`metadata_only` fijo y dejar la derivación para M13— es exactamente el patrón
que este proyecto lleva seis veces cazando: una comprobación que aprueba
porque no mira nada. La derivación se escribe de verdad, consulta esas tablas
de verdad, y las pruebas insertan assets en los tres estados para comprobar
los tres resultados. **La semilla no inserta ningún asset.**

### 2.4 Permisos de los roles de base de datos

`melora_app` recibe `SELECT` sobre las tablas de catálogo y de medios, y nada
más. No escribe catálogo: en M6 el único escritor es la semilla, que corre con
`melora_owner` (ADR-0004 §7.1).

---

## 3. La disponibilidad, que es donde está la privacidad

### 3.1 `track.availability` — compartida, idéntica para todos

Derivada **solo de assets, nunca de jobs** (ADR-0001 §7, ADR-0011 §8, D-83):

| Valor | Condición |
|---|---|
| `available` | hay un `track_asset` cuyo asset está `available` |
| `unavailable` | el asset enlazado está `missing` o `quarantined` |
| `metadata_only` | cualquier otro caso |

En M6 **siempre sale `metadata_only`**, porque no hay assets. Eso no es un
error: es el estado normal de D-38, D-41 y D-44.

### 3.2 `track_list_item.availability` — por usuario, enmascarada

Las siete posiciones y **la precedencia de cinco pasos** de ADR-0011 §10.2 se
implementan enteras, sobre un registro de entradas explícito (audio en la
pool, solicitud propia, pick propio, último intento propio). En M6 las tres
últimas entradas valen siempre "ninguna", así que toda fila sale
`not_available`.

**Se implementa la precedencia completa, no el resultado.** El paso 5 —"sin
solicitud propia y sin audio ⇒ `not_available`, sea cual sea el estado global
del job"— es la regla que impide que un usuario deduzca que otro está
descargando algo (D-83). Es una regla de privacidad, y M13 no debería ser el
milestone que la escriba por primera vez con prisa. Las pruebas de M6 rellenan
esas entradas a mano y comprueban los siete resultados y el orden.

---

## 4. Endpoints

Tres, de lectura pura. **Ninguno declara permiso del catálogo**, porque
ADR-0006 §1 no tiene ninguno para leer catálogo: los 25 identificadores están
congelados y ahí no hay `catalog.read`. Declaran `session-only`
(`requires_session_only()`, M5 §5), así que AT-4, AT-6 y AT-7 los cubren tal
como están.

| Método y ruta | Devuelve |
|---|---|
| `GET /api/v1/artists` | `items[]` de artistas · `next_cursor` |
| `GET /api/v1/artists/{artist_id}` | artista + `albums[]` (desde M10 v2 también `youtube_music_browse_id` y `on_your_server`: `m10-v2-as-built.md` §4) |
| `GET /api/v1/albums/{album_id}` | álbum + `items[]` de `TrackListItem` + `track_list` + `download_summary` |

- **Paginación por cursor opaco** (ADR-0011 §3), orden `name_normalized asc`
  con el id como desempate, `limit` 50 por defecto y 200 máximo. **Sin
  `total`**: un total de catálogo es una estadística de instancia y D-23 lo
  prohíbe.
- **La lista de pistas de un álbum es una TrackList compatible**: mismo
  `TrackListItem` que playlist, mix, liked songs y búsqueda (ADR-0011 §10.1).
  El descriptor es `{ kind: "album", id, supports_bulk_download: false,
  revision: null }` — `false` porque la descarga masiva es M14.
- `user_state` viaja con `is_liked: false`, `in_library: false`,
  `added_at: null`. No es un hueco: en M6 no existe biblioteca privada, así
  que nada está en ella.
- `available_actions[]` es **`[]`** para toda fila. No hay ninguna acción
  servible: el `POST` de descarga es M13. Emitir `download` cuando el endpoint
  no existe sería mentir en el contrato.
- **`external_identities` no se expone** (ADR-0011 §8) — y en M6 no existe.
- `match` no aparece: no hay candidatos hasta M11.

### 4.1 Lo que M6 devuelve de menos que D-08, dicho ahora

D-08 dice que la página de artista muestra **la discografía completa que da la
fuente de metadatos**. En M6 no hay fuente de metadatos: la discografía es la
que haya en el catálogo local. La forma de la respuesta es la definitiva; el
**contenido** es un subconjunto hasta que M7 traiga el proveedor.

Se escribe aquí porque en M7, cuando la misma pantalla empiece a mostrar
álbumes que antes no salían, va a parecer que algo cambió de comportamiento.
No cambió: M6 nunca lo tuvo.

---

## 5. `melora seed --demo-catalog`

### 5.1 Las cuatro guardas del plan

1. **Guarda de entorno.** Si el entorno declarado no es `development`, el
   comando **se niega y no escribe nada**. No hay bandera que lo fuerce.
   - M6 introduce `MELORA_ENVIRONMENT`, con valores `development` · `production`.
   - **El valor por defecto, y el de cualquier valor no reconocido, es el que
     hace fallar el comando.** Un `.env` sin esa variable es un servidor que
     **no** siembra. Lo contrario —ausente significa desarrollo— convierte un
     olvido de configuración en datos de demostración dentro de una instancia
     real, y eso no se deshace con una disculpa.
2. **Guarda de contenido.** Si existe **cualquier fila de catálogo que no esté
   registrada como demo**, el comando se niega. Los datos demo nunca se mezclan
   con catálogo real.
3. **Marcado explícito.** Una tabla `demo_catalog_row (entity_type, entity_id,
   batch_id, created_at)` registra cada fila sembrada. Va en una tabla aparte y
   no como columna en `track`/`album`/`artist` a propósito: el catálogo
   canónico no lleva encima un concepto de desarrollo, y el día que la semilla
   desaparezca se borra una tabla en vez de tocar cinco.
4. **No se registra en producción.** El subcomando solo se añade al parser
   cuando el entorno es `development`; con `MELORA_ENVIRONMENT=production`,
   `melora seed` **no existe** y `melora --help` no lo menciona.

### 5.2 Las cinco propiedades exigidas

| Propiedad | Cómo se consigue | Cómo se prueba |
|---|---|---|
| Determinista | UUID **fijos escritos en la semilla**, sin `uuid4()`; ningún `now()` en los datos | sembrar dos veces en bases limpias y comparar volcados |
| Idempotente | `INSERT … ON CONFLICT DO NOTHING` sobre los ids fijos | sembrar dos veces seguidas: mismo recuento, mismos ids, misma respuesta de la API |
| Solo desarrollo | guardas 1 y 4 | pruebas que fijan el entorno y esperan fallo y **cero escrituras** |
| Identificable | `demo_catalog_row` | consulta directa |
| Reversible | `melora seed --reset-demo-catalog` borra **exactamente** el lote | sembrar → resetear → comprobar que no queda ninguna fila de catálogo ni de `demo_catalog_row` |

### 5.3 Qué contiene

Propuesta: **4 artistas · 7 álbumes** (5 álbumes, 1 single, 1 EP) · **~45
pistas**. Dentro, a propósito:

- una pista que aparece en **dos** álbumes —el original y un recopilatorio—
  para que la relación N:M de `album_track` esté ejercitada de verdad y no solo
  declarada;
- una pista con artista `featured`, para ejercitar `track_artist.role`;
- dos variantes de la misma grabación (`explicit` y `clean`) con
  `variant_key` distinto, que es la regla dura de ADR-0001 §3 hecha visible en
  pantalla;
- **ninguna** pista con audio.

---

## 6. El cliente

### 6.1 La entrada Catálogo

Biblioteca gana una fila **Catálogo** (`implementation-plan.md` §8.3), que
lista los artistas del servidor. Es una **desviación temporal y autorizada**
del diseño de M0: la sección Biblioteca es privada por D-03, y el catálogo no
es biblioteca. En M7 esa entrada la sustituye la búsqueda real, y desaparece.

### 6.2 Artista → álbum → pistas, con las pantallas ya aprobadas

Se reutilizan `artist_screen.dart` y `album_screen.dart`, no se hacen pantallas
nuevas: son las que el owner aprobó en M0 y la fidelidad visual es requisito.
Lo que cambia es de dónde salen los datos.

### 6.3 Los dos controles de funciones que todavía no existen

Regla del owner (2026-09-16): visible pero deshabilitado, sin simular que
funciona.

- **Download de una pista**: se dibuja deshabilitado cuando la fila es
  `not_available` y `download` **no** está en `available_actions[]`.

  > **Corrección (2026-09-28).** Escribí aquí que "el mismo control se habilita
  > solo: no hay andamiaje que borrar después". **Es falso**, y conviene no
  > dejarlo escrito. ADR-0011 §10.6 dice que la ausencia de una acción *oculta*
  > un botón, y el cliente no puede distinguir desde el contrato dos ausencias
  > que significan cosas distintas: "no la tienes porque te falta el permiso"
  > —donde ocultar es correcto— y "no la tienes porque este servidor todavía no
  > la sirve" —donde el owner quiere verla deshabilitada—. Así que sí hay
  > andamiaje: una marca explícita en el cliente, solo para el camino real de
  > M6, que M13 retira cuando el servidor empiece a emitir `download`. Queda
  > anotada como tal en las limitaciones (§8).
- **Download all** del hero: deshabilitado cuando
  `supports_bulk_download == false`. Misma regla, mismo destino (M14).
- **Follow artist** (D-12) y **Save album** (D-18): los dos botones de dato
  privado del hero. Hoy escriben en la biblioteca simulada; sobre una entidad
  **real** del servidor escribirían un identificador real en un almacén de
  mentira. Deshabilitados sobre datos reales hasta M10. Sobre las entidades de
  ejemplo siguen funcionando igual que hoy (D-100).

### 6.4 Qué mocks se retiran y cuáles no

Solo se retira el mock **del camino nuevo**: Catálogo → artista → álbum.
Home, búsqueda, playlists, descargas y administración siguen con
`mock_catalog.dart` hasta su milestone.

Consecuencia que hay que ver de frente: durante M6 la **misma** pantalla de
álbum muestra datos del servidor si se llega desde Catálogo, y datos de
ejemplo si se llega desde Inicio. Es fea, y las alternativas son peores:
apuntar las tarjetas de Inicio al servidor deja media pantalla en "no
encontrado", y montar Inicio sobre el catálogo real significa inventar
secciones de personalización (M23) sobre datos verdaderos, que es la misma
mentira de siempre pero más difícil de detectar. Es §9 P3.

### 6.5 Los modelos de dominio del cliente

`Artist`, `Album` y `Track` llevan hoy campos privados (`isFollowedByUser`,
`isSavedByUser`, `isLiked`) dentro del objeto de catálogo. El contrato los
separa en `user_state` a propósito (ADR-0011 §10.4: ningún endpoint deriva
pertenencia privada de disponibilidad global ni al revés). M6 **no** rehace los
modelos de M0 —eso es trabajo de M8, cuando esos campos tengan por fin un
productor real—, pero el mapeo de las respuestas nuevas los deja en `false` y
la capa de datos **no** los rellena desde el catálogo.

---

## 7. Orden de trabajo

1. `MELORA_ENVIRONMENT` en `Settings`, con el valor por defecto que no siembra.
2. Migración `0006` + `GRANT`s.
3. `catalog/`: modelo, `variant_key`, normalizador versionado, derivación de
   `track.availability`, consultas de navegación con cursor.
4. Proyección de fila (`TrackListItem`) con la precedencia de ADR-0011 §10.2.
5. Los tres endpoints en `interfaces/http/routes/catalog.py`.
6. La semilla, sus dos subcomandos y sus cuatro guardas.
7. Cliente: repositorio de catálogo, controlador, entrada Catálogo, conexión de
   artista y álbum a datos reales, controles deshabilitados.
8. Pruebas en vivo cliente↔servidor del camino completo.
9. Revisión de código, auditoría de seguridad, Owner Test Package.

---

## 8. Limitaciones que M6 va a dejar

1. **Todo el catálogo está sin audio.** El owner no va a poder comparar una
   pista disponible con otra que no lo está: en M6 todas son
   `not_available`. El contraste llega en M13.
2. **`unavailable` no se puede ver en pantalla.** Requeriría sembrar un asset
   falso apuntando a un fichero que no existe, o sea, mentir en la pool de
   medios. Se prueba en los tests, no en la app.
3. **La discografía es local, no completa** (§4.1).
4. **Sin biblioteca privada**: `user_state` siempre en `false`.
5. **`available_actions[]` siempre vacío**, luego los dos controles de descarga
   están deshabilitados.
6. **Doble fuente de datos en las pantallas de detalle** durante M6 (§6.4).
6b. **Andamiaje en el cliente para el control Download deshabilitado** (§6.3):
   una marca explícita en el camino real, porque el contrato no distingue "no
   tienes permiso" de "este servidor aún no sirve esa acción". La retira M13.
7. **`isrc` siempre `NULL`** (ADR-0001 §5 R1) y `merged_into_id` sin productor
   hasta que existan las correcciones administrativas de ADR-0001 §9.
8. **`title_normalized` no tiene consumidor todavía**: lo leerán M7 y M11.
9. **Sin carátulas reales** (D-98): las portadas son el degradado con iniciales
   de M0, y no existe la tabla `artwork`.
10. **La página de artista pierde los oyentes mensuales y "Similar artists"**
    (D-99): desviación consciente del diseño aprobado en M0.

---

## 9. Preguntas para el owner — **respondidas el 2026-09-28**

Las tres se registran en `docs/discovery/open-questions.md` como **D-98**,
**D-99** y **D-100**. El owner aceptó las tres recomendaciones.

### P1 — ¿Las carátulas reales entran en M6? · **Respuesta: A (D-98)**

En el plan escribiste que la semilla carga el catálogo "con artwork" y que
compruebas en pantalla que "artista, álbum y pista se ven con sus datos y su
artwork". Servir imágenes de verdad es bastante más de lo que parece: hace
falta la tabla `artwork`, ingerir ficheros, generar los derivados por perfil
(ADR-0007 §4), el endpoint `GET /api/v1/media/artwork/{id}/{profile}` y el
**MediaTicket** de ADR-0006 §9, que es la misma maquinaria de autorización que
después servirá el audio.

- **A (recomendada): M6 sin bytes de imagen.** Las portadas se siguen
  dibujando con el degradado y las iniciales que aprobaste en M0, que es
  exactamente lo que ves hoy. El campo `artwork` del contrato viaja a `null`,
  que es la verdad: no hay ninguna. Las imágenes reales entran con su propio
  trozo de trabajo, junto a la maquinaria de tickets que el audio necesita de
  todas formas, y con su propia auditoría de seguridad.
- **B: M6 con carátulas reales.** Ves imágenes de verdad en artista y álbum al
  cerrar M6, a cambio de un milestone sensiblemente más largo y de estrenar el
  MediaTicket aquí.

Recomiendo **A** porque el MediaTicket es una credencial de acceso a bytes y
preferiría no construirla de paso, dentro de un milestone cuyo objetivo es
otro.

### P2 — ¿Qué muestra la página de artista en M6? · **Respuesta: A (D-99)**

Tres cosas del diseño de M0 no se pueden llenar con datos verdaderos:

| Elemento | Por qué |
|---|---|
| "1.4M monthly listeners" | **Ya lo decidiste tú en D-32**: lo que YouTube Music no da de forma fiable se elimina o se sustituye por datos reales, no se inventa. Los oyentes mensuales son una estadística social que no tenemos. |
| "Top tracks" | No hay ninguna fuente de popularidad: ni reproducciones (M8), ni datos del proveedor (M7), ni Last.fm (M21). |
| "Similar artists" | No hay fuente de similitud hasta que exista el proveedor o Last.fm. |

- **A (recomendada):** hero circular + nombre + **una lista de pistas del
  artista, etiquetada de forma honesta** (no "Top tracks", porque no lo son) +
  el grid de **Albums**. Los oyentes mensuales desaparecen, y "Similar
  artists" no se dibuja en M6: vuelve con datos reales en el milestone que los
  traiga.

> **Corrección al implementar (2026-09-28).** Planteé esta pregunta más grande
> de lo que el trabajo es. Verificado en el código: los oyentes mensuales **ya
> se retiraron en M0** (`artist_screen.dart`, citando D-52 y D-32), la sección
> "Similar artists" **ya se oculta sola** con la lista vacía, y el título
> "Popular" (`AppStrings.artistTopTracks`) **no lo dibuja ninguna pantalla** —
> es la tercera cadena muerta del proyecto, y se retira. La decisión no cambia;
> el trabajo que implica es casi nulo. Lo que sí queda es deshabilitar los dos
> botones de dato privado (§6.3). Registrado así en D-99.
- **B:** dibujar las secciones vacías con un texto que explique por qué.
- **C:** dejar la pantalla como en M0, con los datos de ejemplo conviviendo con
  los reales.

Recomiendo **A**. **C** es la que menos código toca y la peor: es literalmente
el fallo que encontraste probando M5, una pantalla que enseña datos de ejemplo
al lado de datos reales sin distinguirlos.

### P3 — Durante M6, ¿qué pasa si abres un álbum desde Inicio? · **Respuesta: A (D-100)**

La entrada Catálogo da datos reales. Las tarjetas de Inicio y de Búsqueda
siguen siendo de ejemplo hasta M7 y M23.

- **A (recomendada):** las tarjetas de ejemplo siguen abriendo el álbum de
  ejemplo, igual que hoy. Nada de lo que aprobaste deja de funcionar, y el
  camino real es el que sale de Catálogo. Los mocks mueren pantalla a pantalla,
  cada uno en su milestone.
- **B:** las pantallas de detalle pasan a ser siempre del servidor; las
  tarjetas de ejemplo llevarían a "no encontrado".
- **C:** montar Inicio sobre el catálogo real ya en M6, con secciones
  ("Recently played", "Made for you") que **no** tienen detrás ni historial ni
  personalización.

Recomiendo **A**, y descarto **C** explícitamente: sería inventar secciones
sobre datos verdaderos, que es más difícil de detectar que un mock.

---

## 10. Gate de M6

Los mismos siete pasos: tests automáticos en verde y ejecutados, revisión de
código, auditoría de seguridad, Owner Test Package con navegación real
artista → álbum → pistas desde el cliente, y **APROBADO** del owner.

---

## 11. Hallazgos de revisión pendientes (2026-09-28)

La revisión de código devolvió **seis** defectos reales. **R1 está corregido**
(commit `2e5a7e1`). Los cinco restantes están abiertos y M6 **no se cierra**
hasta resolverlos:

| # | Dónde | Qué está mal |
|---|---|---|
| R2 | `interfaces/http/routes/catalog.py` `_album_detail_body` | `download_summary` **vuelve a derivar** la disponibilidad de cada fila en un segundo bloque, en vez de agregar las que `_track_list_item_body` acaba de calcular. Hoy los dos literales son idénticos, así que el resultado es correcto. Pero ADR-0011 §10.5 define el resumen como la agregación de las filas *tal como las ve ese usuario*, y el docstring de `download_summary` se apoya en que no tiene otra fuente. Con dos sitios de construcción **sí la tiene**: M13 rellenará `own_active_job_phase` donde se construye la fila y se dejará el segundo bloque, y entonces las filas dirán `downloading` mientras el contador diga `0`. La garantía de punto único en la que descansa D-83 desaparece. |
| R3 | `migrations/versions/0006_catalog.py` | `melora_app` recibe `SELECT` sobre `demo_catalog_row`, que no es tabla de catálogo ni de medios. §2.4 dice "y nada más", y el propio docstring de la migración argumenta que un privilegio sin consumidor no se concede -- y luego concede este. No es explotable hoy (nada lo lee), pero es el rol alcanzable desde HTTP y la tabla de la que depende la guarda 2. |
| R4 | `catalog/demo_seed.py` + `entrypoints/cli.py` | El resumen de la semilla imprime `len(_TRACKS)`, no filas escritas. Sembrar dos veces escribe cero filas (idempotencia funcionando) y **dice lo mismo**: "45 pistas". Un operador no puede distinguir "sembrado" de "ya estaba". |
| R5 | `tests/unit/test_variant_key.py` | Un docstring dice que `version_label` pasa por `normalize_title`. Pasa por `normalize_v1`, y que **no** pase por `normalize_title` es justamente lo que AT-8 protege. Una mentira dentro del fichero donde el siguiente lector irá a buscar la regla. |
| R6 | `tests/architecture/test_variant_key_normalizer_pin.py` | AT-8 **sí** caza el error que ocurrió, pero es más estrecha de lo que su docstring promete: solo mira `ast.Name` e `ast.ImportFrom`, así que `import ... as normalization` + `normalization.normalize_title(...)` (un `ast.Import` más un `ast.Attribute`) pasaría verde. Y la prueba complementaria solo exige que exista *alguna* llamada llamada `normalize_v1`, sin comprobar de dónde viene. |

Además, dos anotaciones menores: `AlbumKind` colapsa `compilation` en `album`,
así que el recopilatorio sembrado enseña el rótulo "Album" (consecuencia
consciente de no rehacer los modelos de M0, §6.5, pero merece estar en §8); y
`_NO_PERMISSIONS` en `routes/catalog.py` es un `frozenset` sin parametrizar.

**Cobertura de la revisión, dicha explícitamente porque importa:** el revisor
**no llegó** a `catalog_repository.dart`, `catalog_result.dart`, las cuatro
pantallas de `features/catalog/`, `artist_sections.dart`, los diffs de rutas y
de `app_strings.dart`, ni a **ningún fichero de pruebas** salvo los dos de
`variant_key`. Es decir, el hueco más grande es precisamente el que en M5 dejó
pasar la §5.4 sin implementar: comprobar que cada requisito de esta
especificación tiene código detrás. Falta una segunda pasada sobre esa parte.

La auditoría de seguridad quedó lanzada y su informe no llegó antes de agotar
la sesión.

## 12. Auditoría de seguridad (2026-09-28) — **sin veredicto**

La auditoría devolvió **NO VERIFICADO**, no PASS, y por un motivo que hay que
respetar: **no ejecutó ni una prueba de concepto**. Todo lo que sigue es
inferido leyendo. En este proyecto eso no basta para cerrar un milestone.

| # | Gravedad | Qué dice |
|---|---|---|
| S-A | Media | **AT-8 se puede burlar con `import ... as n` + `n.normalize_title(...)`**: el recorrido solo mira `ast.Name` e `ast.ImportFrom`, nunca `ast.Import` ni `ast.Attribute`. Es la misma clase de comprobación ciega, por tercera vez en este milestone. Coincide con R6 de la revisión. |
| S-B | Media | **Nada fija el comportamiento de `normalize_v1`**, que es lo que no puede cambiar nunca. Los siete vectores de `variant_key` no ejercitan **ninguna** entrada de `_QUOTE_TRANSLATION`, ni seis de las siete de `_DASH_TRANSLATION`, ni el colapso de espacios. Borrar la tabla de comillas dejaría la batería en verde y cambiaría claves ya emitidas. Su docstring dice "congelada para siempre"; la batería no sostiene esa afirmación. |
| S-C | Media-baja | Las cinco acciones con permiso `None` en `_ACTION_REQUIRED_PERMISSION` **fallan abiertas** en cuanto entren en `SERVED_ACTIONS`, mientras las cuatro de descarga fallan cerradas. Y mi guarda nueva comprueba que **existe la clave**, nunca que el **valor** sea correcto: poner `try_again` a `None` deja todo en verde. El docstring de esa guarda promete más de lo que verifica. |
| S-D | Baja hoy, media con M11/M13 | **`--reset-demo-catalog` sí borra filas que no creó**, por cascada: una pista real colocada en un álbum demo pierde su `album_track`, un artista real acreditado en una pista demo pierde su `track_artist`, y con M13 un `audio_asset` real pierde su `track_asset` y queda huérfano con su fichero. Y el reset **no** tiene guarda de entorno, así que es alcanzable en producción. |

**S-D contradice algo que yo afirmé.** En el commit de la semilla escribí que el
reset "borra exactamente el lote y nada más", y la revisión de código lo dio por
bueno. Es verdad para las filas de `artist`/`album`/`track`; es falso para las
relaciones, en cuanto exista cualquier otro escritor de catálogo. Hoy no hay
ninguno —la semilla es el único— así que no es explotable, pero la frase estaba
mal y el arreglo no es reescribir la frase.

**Residuo por diseño, no defecto:** la guarda mira el entorno declarado, nunca
el nombre de la base. `MELORA_ENVIRONMENT=development` con el DSN de producción
siembra producción.

### Lo que la auditoría **no** miró

- **Ninguna prueba de concepto ejecutada** (`python` no estaba en el PATH y se
  agotó su presupuesto antes de usar el venv). S-A y S-B son un script cada una.
- **Los cinco ficheros de pruebas de integración nuevos, sin auditar** (1.835
  líneas). En concreto: si `test_catalog_schema.py` comprueba los `GRANT` de
  verdad o solo repite el docstring, y si `test_catalog_routes.py` afirma la
  **ausencia** de `requested_by` y de estado en vuelo o solo la presencia de lo
  esperado.
- **El diff del cliente, apenas tocado**: `catalog_responses.dart` (693 líneas
  parseando JSON no confiable), `server_catalog_controller.dart` y las tres
  pantallas, sin auditar. Informativo y sin verificar:
  `catalog_repository.dart` interpola `$artistId`/`$albumId` en la ruta sin
  codificar URI.
- **Hipótesis abierta sin resolver:** `_decode_cursor` no acota la longitud ni
  rechaza caracteres de control en la mitad `name_normalized`. Un cursor con
  `\x00` podría acabar en un `503` mal clasificado o en un `500` sin manejar.
  Endurecerlo es barato y no depende de resolver la hipótesis.

### Coincidencias entre las dos revisiones

S-A = R6, y el `SELECT` sobre `demo_catalog_row` = R3. Que dos revisores
independientes den con lo mismo sube su prioridad.

---

## 13. Cierre de las dos revisiones (2026-09-29)

**Las diez cosas están resueltas.** R1 en `2e5a7e1`, R2–R6 y las cuatro de
seguridad en `231ab2e`, más el hueco de cobertura que las dos revisiones
dejaron abierto.

### Lo que faltaba comprobar, comprobado

Las dos revisiones se quedaron sin leer **los cinco ficheros de pruebas de
integración nuevos** (1.835 líneas) y buena parte del cliente. Era el hueco más
grande, y el mismo por el que en M5 se colaron dos secciones de especificación
sin implementar. Revisado:

| Duda que quedó abierta | Resultado |
|---|---|
| ¿`test_catalog_routes.py` afirma la **ausencia** de `requested_by` / `external_identities` / estado en vuelo, o solo la presencia de lo esperado? | **Afirma la ausencia**, sobre el texto crudo de las tres respuestas. No es ciega. |
| ¿`test_catalog_schema.py` comprueba los `GRANT` de verdad o repite el docstring? | **De verdad**: un `SELECT` real por tabla con cada rol. Fue esa prueba la que se puso roja al recortar el privilegio de `demo_catalog_row`, que es la señal de que miraba. |
| ¿`test_catalog_availability.py` inserta assets en los tres estados? | Sí, y además el caso de precedencia y el colapso de `downloading`/`validating`. |
| ¿El recorrido de cursor visita cada artista una vez? | Sí: igualdad exacta de conjuntos, sin duplicados y con tope de vueltas. |
| ¿El tope de `limit` se comprueba de verdad? | La prueba de integración **no puede** distinguir 200 de 500 con un artista, y **lo dice en un comentario**, remitiendo a la prueba de dominio que sí lo fija. Es la postura correcta: no afirma más de lo que verifica. |
| ¿El cliente rellena algún campo privado desde el catálogo? | No: `isLiked`, `isSavedByUser` e `isFollowedByUser` son `false` literales, y el camino real **no importa ningún mock**. |
| ¿Los botones deshabilitados lo están de verdad? | Sí: `onPressed: null` en Follow y en Save, y las dos pantallas reales pasan el andamiaje del control Download. |
| ¿Se retiró la cadena muerta `artistTopTracks`? | Sí, no queda ninguna referencia. |

### AT-4/AT-6/AT-7 **sí** ven las tres rutas nuevas

Era el único punto que la auditoría dejó abierto sobre estas rutas, y merecía
comprobarse porque **una ruta que no está registrada no puede violar nada**:
"cero violaciones" se cumple igual de bien con la app vacía. El registro
auditado devuelve las doce rutas, incluidas las tres de catálogo, y hay una
prueba nueva que las nombra y exige que declaren `session-only`.

**Su primera versión estuvo ciega, y conviene que quede escrito.** Filtraba por
`isinstance(route, APIRoute)` sobre `app.routes` y encontraba **cero rutas**: en
esta versión de FastAPI los routers incluidos aparecen como `_IncludedRouter`.
La prueba que iba a demostrar que nada estaba ciego pasó su primera ejecución
mirando una lista vacía. Ahora recorre con `walk_routes`, **la misma maquinaria
que usan las tres comprobaciones**, y se verificó que se pone roja al dejar el
router de catálogo sin registrar mientras las otras catorce de AT-4 siguen en
verde.

Van **nueve** comprobaciones ciegas en este proyecto, tres de ellas en M6 y las
tres escritas por mí. La lección ya no es "escribe la comprobación": es que una
comprobación nueva no cuenta hasta haberla ejecutado contra el fallo que dice
cazar, y que afirmar sobre un registro distinto del que recorre la comprobación
real no demuestra nada sobre la comprobación real.

### Un falso rojo que causé yo

La primera batería completa tras estos arreglos dio **cinco fallos** en
`test_identity_schema.py` que desaparecieron al repetir. No era flaky del
código: arrancar una API contra `melora_ci` para las pruebas en vivo
**bootstrapea un Owner**, y esas pruebas comprueban que solo puede existir uno
-- y lo borran como efecto colateral, así que a la tercera vuelve el verde. Un
fallo que se cura repitiendo es peor que uno que se queda. Documentado en
`MeloraClient/README.md` con el paso de limpieza; el arreglo de fondo es una
base aparte para las pruebas en vivo.

---

## 14. Lo que encontró el owner probando (2026-09-30)

**El catálogo se pedía una sola vez por arranque de la app.** Probando M6-E,
retiró la semilla del servidor, volvió a entrar en Catálogo y seguía viendo los
cuatro artistas; hacía falta cerrar y abrir la app para ver el estado vacío.

La pantalla solo cargaba cuando el estado era `idle`, y ese estado vive en un
provider global que sobrevive a salir de la pantalla. Así que **no había
ninguna forma de ver un catálogo que había cambiado**, que en un milestone cuyo
objetivo es enseñar datos del servidor es un fallo de fondo, no un detalle de
refresco.

No lo cazó ninguna prueba porque todas cargaban una vez y comprobaban el
resultado. Ninguna cargaba **dos veces con datos distintos**, que es justo lo
que hace un usuario al salir y volver a entrar. Ahora hay tres: el catálogo
vaciado se ve vacío, refrescar con datos en pantalla no parpadea con el
esqueleto de carga, y un refresco fallido lo dice en vez de enseñar una copia
que no se ha podido confirmar (de lo que depende M6-F).

El refresco se comporta a propósito distinto de `loadMoreArtists` ante un
fallo: allí falló *una página más* y lo ya mostrado sigue siendo válido; aquí
el usuario ha pedido ver el catálogo otra vez.

**La entrada Catálogo estaba descrita solo para móvil.** El caso M6-A decía
"entre las filas", y en escritorio es un botón de la cabecera; el owner tuvo
que preguntar si se refería a eso. Segunda vez que un caso mío describe algo
que no coincide con lo que la app enseña, después de M5-E. Melora tiene dos
shells deliberadamente distintos: un caso que nombra un elemento de interfaz
tiene que decir su forma en los dos.

**El contenido anterior se enseñaba como si estuviera confirmado.** Probando
M6-F con la API parada, el owner vio los cuatro artistas un par de segundos y
luego el error, y preguntó si debía ser así. No: el arreglo del refresco
conservaba lo visible para no parpadear, pero sin decir que lo estaba
recomprobando -- y durante esos segundos esos artistas eran pulsables.

La respuesta no era volver a vaciar la pantalla en cada entrada, que parpadea
con el esqueleto cada vez que vuelves de un artista. Ahora la lista se conserva
**y se anuncia**: un indicador **Checking…** junto al título mientras la
petición está en vuelo, en los dos shells. Es la diferencia entre enseñar datos
sin confirmar y enseñarlos diciendo que no están confirmados.

Al implementarlo rompí el layout de escritorio envolviendo la cabecera en un
`Row`: su primer hijo es un `Expanded`, que no puede vivir dentro de un ancho
sin acotar. **Lo cazó la prueba de rutas**, que construye cada pantalla -- la
misma prueba que en su día solo comprobaba que no lanzara. `DesktopPageTitle`
ya tenía un hueco `trailing` para esto, y ahora lo usa.
