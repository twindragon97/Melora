# La cola son dos listas — modelo, orden y camino

> Estado: **plan**, escrito el 2026-10-13.
> Lo fija: **D-138** (el owner: *«pues vamos a hacer lo mismo que Spotify»*, y
> encadenar al terminar, que revierte **D-125**).
> Reencuadra: **D-136** (la pregunta no era cómo pintar la fila, era qué lista
> se estaba pintando) y **D-137(c)** (`RepeatMode.all` quedaba incoherente).
> ADR que la respalda: **ADR-0019**.

## 0. Calidad de la fuente, dicha por delante

La **estructura de tres secciones** (`Now playing` → cola manual → resto del
contexto) y la **prioridad de la cola manual sobre el contexto** aparecen
consistentes en todas las fuentes consultadas, y se adoptan como **decisión**.

**No hay documentación oficial de Spotify para esta pantalla.** Las etiquetas
exactas salen de foros de su comunidad y de artículos de terceros, y **varían
entre versiones y plataformas**. Así que los **textos** de §5 son una
**propuesta revisable**, no un hecho verificado. Si el owner prefiere otras
palabras, cambiarlas no toca nada de §1–§4.

## 1. El modelo de datos

Dos listas y un contexto, con un cursor que no se mezcla.

```dart
enum QueueSection { userQueue, context }

class QueueState {
  final List<String> trackIds;   // EL CONTEXTO: álbum/playlist que suena
  final int currentIndex;        // posición DENTRO DEL CONTEXTO; -1 si no hay
  final List<String> userQueueTrackIds;        // "Next in queue", FIFO
  final String? userQueueNowPlayingTrackId;    // != null => suena la lista del usuario
  final String? playingFromLabel;              // describe SOLO el contexto
  final String? playingFromRouteTarget;
}
```

**El nombre `trackIds` se conserva a propósito en las primeras etapas** (§6):
hoy `setQueue` llena la única lista que hay, y en el modelo nuevo llena el
contexto — es el *mismo* significado, así que ~50 llamadas a `setQueue` y ~30
asserts sobre `.trackIds` en pruebas siguen valiendo sin tocarse. El renombrado
a `contextTrackIds` es la etapa **P5**, opcional y sin comportamiento.

### 1.1 Derivados (no se guardan)

| derivado | cómo |
|---|---|
| `nowPlayingTrackId` | `userQueueNowPlayingTrackId ?? trackIds[currentIndex]` (o `null` si `currentIndex` fuera de rango) |
| `nowPlayingSection` | `userQueue` si `userQueueNowPlayingTrackId != null`, si no `context` |
| `contextUpNextTrackIds` | `trackIds.sublist(currentIndex + 1)`; toda la lista si `currentIndex < 0` |

### 1.2 Qué pasa con `currentIndex` cuando suena la lista del usuario

**No se mueve, y no apunta a lo que suena.** Su significado pasa a ser *«la
última pista del contexto que sonó, o la que está sonando»*, o sea **el punto
de reanudación del contexto**. Lo que suena ahora puede no estar ahí.

Ejemplo medido contra el modelo (álbum `1,2,3,4`, suena `2`, el usuario añade
`X` y `Y`):

| paso | `currentIndex` | `userQueueTrackIds` | `userQueueNowPlayingTrackId` | suena |
|---|---|---|---|---|
| suena 2 | 1 | `[X, Y]` | `null` | 2 |
| 2 acaba | 1 | `[Y]` | `X` | X |
| X acaba | 1 | `[]` | `Y` | Y |
| Y acaba | **2** | `[]` | `null` | 3 |

La pista que suena desde la lista del usuario **se saca de la lista** al
empezar a sonar (se *consume*), y vive en `userQueueNowPlayingTrackId`. Eso es
lo que hace que «se consume una vez y desaparece» sea cierto en el estado y no
solo en la pantalla, y lo que permite que `repeat one` pueda repetirla (§4).

### 1.3 Invariantes

- **I1** `userQueueNowPlayingTrackId` nunca está dentro de `userQueueTrackIds`.
- **I2** `currentIndex` solo indexa `trackIds`. La siguiente del contexto es
  siempre `currentIndex + 1`, venga lo que suena de donde venga.
- **I3** el aleatorio **solo** reescribe `trackIds`. Nunca toca
  `userQueueTrackIds`.
- **I4** `playingFromLabel`/`playingFromRouteTarget` describen el contexto y
  solo cambian en `setQueue`.
- **I5** cambiar de contexto **no** vacía la lista del usuario (§2.3).

### 1.4 `_tracksById` y un requisito explícito

`QueueController._tracksById` (añadido el 2026-10-13, fuera del estado) sigue
igual y sigue siendo **la única forma de resolver una pista del servidor por
id**: no existe un buscador global de pistas del servidor, y
`CatalogController.trackById` es solo el catálogo simulado de M0.

> **Requisito R1.** Toda vía que mete un id en cualquiera de las dos listas
> tiene que pasar además la `Track`. Hoy lo cumplen `playList` (vía
> `tracksByTrackId`) y `handleTrackAction` (vía `track:`). Una vía nueva que no
> la pase produce una fila que no se puede pintar y una pista que no puede
> sonar — el defecto de D-136, por la puerta de al lado.
>
> **Requisito R2 (alternativa, no supuesta).** Si en algún momento hace falta
> encolar por id sin tener la `Track` a mano (deep link, cola persistida,
> notificación del sistema), **hará falta un resolutor de pistas del servidor
> por id**, que hoy **no existe**. Es trabajo de servidor + cliente y no entra
> aquí; queda escrito para que nadie lo dé por hecho.

## 2. La API de `QueueController`

| método | qué hace |
|---|---|
| `setQueue(ids, {startIndex, fromLabel, fromRouteTarget, tracksByTrackId})` | **firma intacta.** Sustituye el contexto, fija `currentIndex`, pone `userQueueNowPlayingTrackId = null`. **No toca la lista del usuario** (I5) |
| `playNext(id, {track})` | inserta en la **cabeza** de `userQueueTrackIds` |
| `addToQueue(id, {track})` | **añade al final** de `userQueueTrackIds` |
| `advance({required bool wrapContextAtEnd}) → String?` | decide y aplica la siguiente (§3). Devuelve el id nuevo, o `null` si no hay nada |
| `retreat({required bool wrapContextAtEnd}) → String?` | simétrico hacia atrás (§3.3) |
| `jumpToContextIndex(int index)` | fija `currentIndex`, limpia `userQueueNowPlayingTrackId` |
| `jumpToUserQueueIndex(int index)` | saca `0..index`; `index` pasa a sonar, **los saltados se descartan** (Q3) |
| `removeAt(QueueSection, int index)` | quita de la sección indicada |
| `reorder(QueueSection, int old, int new)` | reordena **dentro** de una sección; sin movimientos entre secciones (Q4) |
| `clearUserQueue()` | vacía `userQueueTrackIds`. **No toca el contexto** (Q1) |
| `setShuffle(bool)` | §4 |
| `trackForTrackId(id)` | sin cambios |

**Dos cosas que salen de esta tabla y conviene ver:**

1. **`playNext` y `addToQueue` dejan de corromper el contexto.** Hoy insertan
   en la misma lista que el álbum, así que «Play next» cambiaba el álbum que el
   usuario estaba escuchando. Eso desaparece sin código extra.
2. **El aleatorio deja de tocar lo añadido a mano, gratis.** `setShuffle` ya
   reescribe solo `trackIds`; en cuanto `playNext`/`addToQueue` escriben en
   otra lista, I3 se cumple **sin cambiar `setShuffle`**.

### 2.1 Decidir «qué suena ahora» se muda a la cola

Hoy `PlaybackController._advanceQueue` hace la aritmética de índices
(`currentIndex + 1`, `clamp`, `wrapAtEnd`) y luego pregunta a la cola qué
quedó. Con dos listas esa aritmética **no es resoluble desde fuera**, así que
`advance`/`retreat` viven en `QueueController`, que es el dueño del orden.

Sigue sin haber ciclo: la cola no importa ni llama a `PlaybackController`; solo
devuelve un id. `PlaybackController` conserva lo suyo — posición, estado,
`playTrack`, `startRealAudioIfAvailable`, `_finishWithNothingToChain`.

### 2.2 Insertar sin nada sonando

Si no suena nada (`currentIndex < 0` **y** `userQueueNowPlayingTrackId ==
null`), `playNext`/`addToQueue` **consumen de inmediato** la pista insertada:
pasa a `userQueueNowPlayingTrackId`. Conserva exactamente el comportamiento de
hoy (`_currentIndexAfterInsertWhenEmptyBefore`) y sus pruebas. **No arranca
audio**: eso lo sigue decidiendo quien llame al reproductor. (Q9)

### 2.3 Cambiar de contexto conserva la cola manual

Darle Play a otro álbum sustituye el contexto y **deja intacta** la lista del
usuario. Es lo que el owner describió como *«mantiene su posición aunque te
muevas por el contexto»*, y es la diferencia práctica entre las dos listas:
una es «este álbum, ahora», la otra es «esto, cuando toque».

## 3. El orden de reproducción

### 3.1 Al terminar una pista, y al pulsar «siguiente»

Un solo algoritmo, en este orden. **Lo primero que se cumple gana.**

1. `repeat == one` → **la misma pista otra vez**. No consume la lista del
   usuario y no mueve `currentIndex` (§4.2).
2. `userQueueTrackIds` no está vacía → **saca la cabeza**, pasa a
   `userQueueNowPlayingTrackId`. `currentIndex` **no se mueve**. *(La cola
   manual tiene prioridad sobre el contexto: es el punto confirmado.)*
3. `currentIndex + 1 < trackIds.length` → esa pista del contexto;
   `userQueueNowPlayingTrackId = null`.
4. `wrapContextAtEnd` (= `repeat == all`) y el contexto no está vacío →
   `currentIndex = 0`, `userQueueNowPlayingTrackId = null`.
5. Si no, **no hay nada**: `advance` devuelve `null` (§3.2).

El paso 2 va **antes** del 4 a propósito: con `repeat == all`, en la última
pista del álbum y con `X` encolada a mano, suena `X` y **después** vuelve el
álbum al principio.

Los pasos 2 y 3 también resuelven la pregunta de D-137(c): el final natural y
la pulsación de «siguiente» usan **el mismo** algoritmo, y la única diferencia
entre ellos es qué pasa cuando devuelve `null`.

### 3.2 Qué pasa al acabar lo último de todo

`advance` devolvió `null` — lista del usuario vacía, contexto agotado, sin
`repeat == all`. **Nada cambia respecto a hoy**, y eso es deliberado: es lo que
el owner aprobó el 2026-10-13 y está en `_finishWithNothingToChain`.

| disparador | qué pasa |
|---|---|
| **final natural**, pista real | se calla el motor, rebobina a `0:00`, estado `paused`, y **la pista se queda en pantalla** |
| **final natural**, pista mock de M0 | `stop()` tal cual (tiene pruebas y pantallas que dependen de ello) |
| **«siguiente» pulsado** | **el botón no hace nada**: no toca `state` ni el motor |

**No hay autoplay ni radio al terminar** (§7).

### 3.3 «Anterior»

1. Si suena algo de la lista del usuario → vuelve a `trackIds[currentIndex]`,
   la pista del contexto que quedó interrumpida. La pista encolada **ya está
   consumida y no vuelve** a la lista. (Q5)
2. Si suena el contexto y `currentIndex > 0` → `currentIndex - 1`.
3. Si `currentIndex == 0` y `repeat == all` → última del contexto.
4. Si no → **no hace nada** (nunca vacía el reproductor; es el arreglo de hoy).

«Anterior» nunca lo dispara el final de una pista, así que siempre es un gesto
explícito y siempre puede arrancar audio real.

## 4. El aleatorio

**Solo se aplica al contexto** (I3). La lista del usuario mantiene su orden de
llegada, siempre, en los dos sentidos del interruptor.

### 4.1 Encender y apagar a mitad

| acción | qué hace | de dónde sale |
|---|---|---|
| **encender** | baraja `trackIds` **dejando en su sitio la pista de `currentIndex`**, y re-apunta `currentIndex` a ella | es lo que hace hoy `_shuffledKeepingCurrentInPlace`; se conserva |
| **encender con `currentIndex == -1`** | baraja todo | |
| **apagar** | restaura el orden guardado y re-apunta `currentIndex` a **la misma pista**, no a la misma posición | se conserva, incluido que lo quitado entre medias no vuelve y lo añadido va al final |
| **contexto nuevo con el aleatorio ya encendido** | llega barajado entero y empieza por la posición 0 del orden barajado | se conserva |

Si lo que suena viene de la lista del usuario, se **ancla igualmente** la pista
de `currentIndex`: es el punto de reanudación del contexto y moverlo cambiaría
a qué pista se vuelve.

### 4.2 La semilla fija estorba, y hay que cambiarla

`_shuffleSeed = 20260916` se puso para que M0 fuera determinista, y el propio
docstring ya anticipa que *«cuando exista reproducción real, la semilla pasará
a ser aleatoria por sesión»*. **Ese momento es ahora**: con audio real, barajar
el mismo álbum dos veces da **exactamente el mismo orden**, y eso es un defecto
de producto visible — un aleatorio que no es aleatorio.

**Decisión:** la fuente de azar se **inyecta**, igual que el proyecto ya hace
con `playbackSchedulerProvider`:

- producción: `Random()` nuevo **en cada `setShuffle(true)` y en cada
  `setQueue` que baraje** (una semilla por barajado, no por app).
- pruebas: se sobreescribe el provider con `Random(20260916)`, así que las que
  afirman un orden exacto siguen verdes cambiando una línea de `setUp`.

Es etapa **P4** y no bloquea nada de §1–§3.

## 5. Qué muestra cada pantalla

**Tres secciones, de arriba abajo, iguales en móvil y en escritorio.** Hoy no
coinciden: el móvil tiene una sección «Next up» cuyo hueco vacío habla de la
lista del usuario y cuyo contenido es el contexto, y el escritorio lista el
contexto bajo el mismo título. **Esa sección se parte en dos** en las dos
shells.

| # | sección | contenido | controles |
|---|---|---|---|
| 1 | **Now playing** | `nowPlayingTrackId`, venga de donde venga | — |
| 2 | **Next in queue** | `userQueueTrackIds` | **«Clear» en este encabezado**, reordenar, quitar |
| 3 | **Next from \<label\>** | `contextUpNextTrackIds` | reordenar, quitar |

- Sección 2 **vacía**: se pinta la tarjeta discontinua de hoy con
  `queueNothingNext` / `queueNothingNextSub` — *«Nothing queued / Use Add to
  queue on any song to line it up here.»* Ese texto **se escribió para esta
  lista** y por primera vez es verdad. No se cambia.
- Sección 3 **vacía o sin contexto**: la sección **no se pinta**. No lleva
  estado vacío propio.
- **Pantalla entera vacía** (nada sonando y las dos listas vacías): sigue el
  `EmptyState` de hoy, `queueEmpty`.
- **«Clear» solo aparece si la lista del usuario tiene algo**, y solo la vacía
  a ella (Q1).
- Las filas de las dos secciones se pintan igual que hoy, con el respaldo de
  `trackForTrackId` para pistas del servidor que el catálogo simulado no
  conoce (el arreglo de D-136, que **las dos secciones heredan**).

### 5.1 Textos (propuesta revisable, §0)

| constante | valor | nota |
|---|---|---|
| `queueNowPlaying` | `Now playing` | ya existe |
| `queueNextInQueue` | `Next in queue` | **nuevo** |
| `queueNextFrom(label)` | `Next from <label>` | **nuevo**, con el nombre de la fuente en el encabezado |
| `queueNextUp` | `Next up` | **se reutiliza** como encabezado de la sección 3 cuando el contexto no trae `fromLabel` (`setQueue` lo tiene opcional). Deja de significar dos cosas |
| `queueMeta(count, source)` | `3 · Rock Classics` | ya existe. En la sección 2 se usa con `source: null` (solo el contador); en la 3, el nombre ya está en el título, así que **solo el contador** |
| `queueNothingNext`, `queueNothingNextSub` | sin cambios | ahora describen la sección correcta |

### 5.2 La tarjeta «Playing from»

Con el nombre de la fuente en el encabezado de la sección 3, **el label
aparecería dos veces**. La tarjeta (M:L811-822, `_PlayingFromCard` y
`_PlayingFrom`) es además **el único camino de vuelta al contexto**, por su
botón «Open».

**Decisión para P1: se mantiene tal cual.** Es una pieza del prototipo, que es
verdad visual, y quitarla sin que el owner la haya visto en pantalla junto al
encabezado nuevo sería decidir por él. La duplicación es deliberada y
temporal — y queda como **Q2**, con la recomendación de mover el «Open» al
encabezado de la sección 3 y retirar la tarjeta.

## 6. El camino: cinco etapas, cada una probable a mano

**Ninguna etapa deja la app incoherente.** Y el truco que lo hace barato está
en §1: `setQueue` no cambia de firma y `trackIds` no cambia de significado.

### P0 — Encadenar al terminar (D-138). **Primero, e independiente de todo lo demás.**

Medido hoy: `playback_controller.dart:455-462` sigue diciendo *«D-125 sigue en
pie»* y **no arranca audio** en el final natural (`if (!firedByTrackEnd)`).
O sea que **encadenar no está implementado todavía**, y es lo que el owner
pidió primero.

- Quitar la guarda, para que el final natural arranque el audio de la
  siguiente igual que «siguiente» pulsado.
- Esto **cierra D-137**: el estado «sonando en silencio con el reloj en 0:00»
  existía precisamente porque se avanzaba sin cargar el motor.
- El camino de los mocks de M0 no cambia: `startRealAudioIfAvailable` es no-op
  sin `assetId`.
- `_finishWithNothingToChain` y `_pauseAtNaturalEnd` **no se tocan**.
- **Prueba del owner:** darle Play a un álbum real y oírlo entero sin tocar
  nada.

### P1 — Las dos listas: modelo, orden y las dos pantallas

Es **una pieza**, aunque toque varios ficheros: una cola manual que suena sin
verse, o que se ve sin sonar, no es probable. Incluye `QueueState`, los métodos
de §2, `advance`/`retreat`, las dos pantallas de §5 y los textos de §5.1, más
**sus pruebas unitarias** (`queue_controller_test.dart`).

Coste conocido, para que nadie se lo encuentre: `jumpTo`, `removeAt`,
`reorder` y `clear` **sí** cambian de firma. Son ~27 usos en
`queue_controller_test.dart` y 2 sitios por pantalla. Mecánico y acotado a
esos ficheros. `setQueue` y `.trackIds`, lo caro, no se tocan.

- **Fuera de P1:** el renombrado (P5), la semilla (P4), `repeat == all` (P3).
- **Prueba del owner:** sonando un álbum, «Add to queue» en tres canciones de
  otro sitio → aparecen bajo *Next in queue*, el resto del álbum bajo *Next
  from \<álbum\>*; suenan las tres primero y desaparecen al sonar; luego sigue
  el álbum donde lo dejó. Y «Play next» mete en cabeza sin descolocar el álbum.

### P2 — Pruebas de widget y de integración de P1 (encargo aparte)

Por la regla de M13: implementar y escribir la prueba de integración no cabe en
un encargo. Arranca con el código puesto y sabiendo qué falla. Cubre: las dos
secciones en las dos shells, la fila alcanzable de una pista del servidor en
**cada** sección (D-136 en las dos mitades) y la secuencia completa del cuadro
de §1.2.

### P3 — `repeat == all` da la vuelta al contexto

Casi todo sale ya de §3.1 (el paso 4). Lo que P3 añade es **confirmarlo y
probarlo**, con los dos casos que importan: el wrap ocurre **después** de
drenar la lista del usuario, y la lista del usuario **no se repite**.

- **Prueba del owner:** álbum de tres pistas con «repetir todo» → vuelve a
  empezar. Con una canción encolada a mano en la última → suena la encolada y
  **después** vuelve a empezar el álbum; la encolada **no** vuelve a sonar.

### P4 — La semilla deja de ser fija (§4.2)

Provider de azar inyectado, `Random()` en producción, `Random(20260916)` en las
pruebas que afirman un orden.

- **Prueba del owner:** barajar el mismo álbum dos veces y oír dos órdenes
  distintos.

### P5 — Renombrado `trackIds` → `contextTrackIds` (opcional, sin comportamiento)

Un commit mecánico. **Vale la pena** porque «una palabra con dos significados»
es exactamente la clase de defecto que D-136 y D-138 describen, y dejarla en el
campo central del estado la mantiene viva. Pero es churn sin pago funcional:
si el owner prefiere cero ruido sobre ~30 asserts, **se descarta sin coste para
nada de lo anterior**.

## 7. Qué se queda fuera, y por qué

> Lo de esta tabla que sigue siendo trabajo candidato está indexado en
> [`docs/improvements.md`](../improvements.md), la lista única de mejoras.

| fuera | por qué |
|---|---|
| **Autoplay / radio** al agotar el contexto (Spotify sigue con pistas parecidas) | necesita recomendaciones del servidor (territorio de ADR-0014). Y hoy el final de todo tiene un comportamiento que el owner **ya aprobó** (§3.2); cambiarlo es una decisión de producto aparte |
| **Smart shuffle** | ídem: no es un orden, es una generación |
| **Arrastrar entre secciones** | «meter una pista del álbum en la cola manual» arrastrando es un significado nuevo que nadie ha pedido. Reordenar dentro de cada sección cubre lo que hoy se puede hacer (Q4) |
| **Historial / «anterior» que recupere lo consumido** | pide una tercera lista y contradice «se consume una vez». §3.3 define el anterior sin ella |
| **Persistir la cola** entre arranques o entre dispositivos | es estado de servidor (ADR-0009) y arrastra el requisito **R2** |
| **Encolar un álbum o playlist entero** a la cola manual | es una vía de inserción más, no un cambio de modelo. Cabe después sin tocar §1 |
| **Controles del sistema** (teclas de medios, panel de Windows, notificación) | ya fuera por D-125 y ADR-0018 §7, sin medir |
| **Honrar un `startIndex` explícito con el aleatorio encendido** | hoy ningún sitio de `lib/` pasa `startIndex` (solo 2 llamadas: `detail_scaffold.dart:624` y `desktop_home_screen.dart:253`), así que es latente, no vivo. Es **Q6** |

## 8. Preguntas para el owner

Ninguna de estas bloquea P0 ni P1; las marcadas con ★ cambian lo que él verá.

1. ★ **Q1 — «Clear».** Vacía **solo** la cola manual; el álbum sigue sonando.
   ¿Hace falta además alguna forma de cortar el contexto? Hoy «Clear» borraba
   todo lo que venía detrás, y eso se pierde.
2. ★ **Q2 — el label duplicado.** Con «Next from \<álbum\>» de encabezado, la
   tarjeta «Playing from» repite el nombre. ¿Se queda por su botón «Open»
   (lo que propongo para P1, para que él lo vea), o se mueve el «Open» al
   encabezado y se retira la tarjeta?
3. **Q3 — tocar el 3.º de la cola manual.** Propongo **descartar** los dos
   saltados, como Spotify. Alternativa: que se queden y suenen después.
4. **Q4 — arrastrar entre secciones:** prohibido en la propuesta. ¿Vale?
5. **Q5 — «anterior» desde una pista encolada a mano:** vuelve a la pista del
   álbum que quedó interrumpida, y la encolada **no vuelve** a la lista.
   ¿Vale?
6. **Q6 — aleatorio + elegir pista.** Con el aleatorio encendido, tocar la
   pista 5 de un álbum hoy **ignora** la elección y suena otra. ¿Debería sonar
   la 5 y barajarse el resto? (No hay ninguna pantalla que lo haga hoy.)
7. ★ **Q7 — la semilla.** Propongo orden distinto en cada barajado (P4).
   Confirmar que es lo que quiere y que no echará en falta el determinismo
   para probar a mano.
8. **Q8 — el final de todo.** La última pista se queda en pantalla, pausada y
   rebobinada a `0:00`, y «siguiente» no hace nada. Es lo de hoy y lo
   conservo. Confirmar que no quiere que siga sonando «algo parecido».
9. **Q9 — «Add to queue» sin nada sonando.** Hoy esa pista pasa a ser la
   actual (sin arrancar audio) y lo conservo. ¿O debería quedarse solo
   encolada, esperando un Play?
