# Pantalla de cola — qué dicen los prototipos

Extracción dirigida (2026-10-13) para decidir si el modelo de **dos listas** estilo Spotify
(«Next in queue» manual + «Next from \<fuente\>» contextual) está cubierto por los prototipos
o es una decisión nueva de producto.

Ficheros leídos (sólo la zona de cola, no completos):

- `Melora UI-UX Design/Melora App.dc.html` (móvil): marcado líneas **762-825**; textos `t`
  líneas **911-921** (en) y **976-986** (es); estado y bindings líneas **1041-1043**, **1413-1419**.
- `Melora UI-UX Design/Melora App Desktop.dc.html` (escritorio): marcado líneas **665-757**;
  textos `t` líneas **877-878** (en) y **904-905** (es); bindings líneas **1117**, **1191-1212**.

Convención: **OBSERVADO** = está literal en el fichero. **LECTURA MÍA** = interpretación.
**DESCONOCIDO** = el prototipo no lo dice.

---

## 1. Cuántas secciones tiene la cola

**OBSERVADO — móvil: tres bloques verticales, una sola lista de pistas.**
Dentro del contenedor scrollable (`App.dc.html:769`, `gap:22px`):

1. `{{ t.nowPlayingLabel }}` — tarjeta de la pista actual (líneas 770-784).
2. `{{ t.nextUp }}` + contador a la derecha — **la única lista** (`sc-for list="{{ queueRows }}"`,
   líneas 786-810).
3. `{{ t.fromSource }}` — tarjeta de la fuente (líneas 812-822).

**OBSERVADO — escritorio: los mismos tres bloques**, en el panel lateral de 312 px
(`Melora App Desktop.dc.html:666`), pestaña `queue`: `nowPlayingLabel` (702-715),
`nextUp` + lista única (716-747), y tarjeta de fuente **sin encabezado de sección** (748-755).

**OBSERVADO — el modelo de datos del prototipo es una sola lista plana:**

- móvil `App.dc.html:1041` → `queue: ['highway', 'shoot', 'black', 'puppets']`
- escritorio `Desktop.dc.html:923` → `queue: ['highway', 'shoot', 'puppets', 'kashmir']`
- ambos derivan las filas filtrando la pista en curso:
  `queueRows: s.queue.filter(id => id !== s.playing)` (`App.dc.html:1416`,
  `Desktop.dc.html:1117` + `1203`).

No hay segunda colección, ni marca de origen por fila, ni separación manual/contexto.

---

## 2. Textos literales

### Móvil (`Melora App.dc.html`)

| clave | inglés (L911-921) | español (L976-986) |
|---|---|---|
| `queue` | `'Queue'` | `'Cola'` |
| `clearQueue` | `'Clear'` | `'Vaciar'` |
| `nowPlayingLabel` | `'Now playing'` | `'Reproduciendo'` |
| `nextUp` | `'Next up'` | `'A continuación'` |
| `fromSource` | `'Playing from'` | `'Suena desde'` |
| `queueEmptyTitle` | `'Nothing queued'` | `'La cola está vacía'` |
| `queueEmptySub` | `'Melora will keep playing from Rock Classics when this track ends.'` | `'Melora seguirá con Rock Classics cuando acabe esta pista.'` |
| `open` | `'Open'` | `'Abrir'` |
| `playlistOf` | `'Playlist'` (L931) | `'Playlist'` (L996) |
| `playingFrom` | `'Now playing'` (L911) | `'Reproduciendo'` (L976) |

Trampa de nombres **OBSERVADA**: la clave `playingFrom` del móvil **no** dice «Playing from»;
vale `'Now playing'` y se usa como kicker centrado del reproductor expandido
(`App.dc.html:727`), no en la cola. La etiqueta «Playing from» es `fromSource`.

Otros literales observados en la cola móvil:

- Contador de la sección `nextUp`: `queueMeta` = `n + ' · ' + 'Rock Classics'`
  (`App.dc.html:1418`; el nombre está *hardcodeado* idéntico en ambos idiomas).
- Tarjeta de fuente: iniciales `RC`, título literal `Rock Classics` (L817), subtítulo
  `{{ t.playlistOf }} · joel` → renderiza **`Playlist · joel`** (L818).
- Toast de vaciado: `'Queue cleared'` / `'Cola vaciada'` (`App.dc.html:1419`).
- `aria-label` de los controles de la cola: `"Back"` (L765), `"Remove"` (L807).
- Botón de abrir la cola desde el reproductor: `aria-label="Queue"` (L728) y botón de texto
  `{{ t.queue }}` (L757).

### Escritorio (`Melora App Desktop.dc.html`)

Mismas claves y mismos valores **salvo el estado vacío en inglés**, que cambia un verbo:

| clave | inglés (L877-878) | español (L904-905) |
|---|---|---|
| `queueEmptySub` | `'Melora keeps playing from Rock Classics when this track ends.'` | `'Melora seguirá con Rock Classics cuando acabe esta pista.'` |

(«keeps», no «will keep». El resto —`Queue`, `Clear`, `Now playing`, `Next up`,
`Playing from`, `Nothing queued`, `Open`— es idéntico.)

Otros literales observados: toast `'Queue cleared'` / `'Cola vaciada'` (`Desktop.dc.html:1208`),
`aria-label="Queue"` en el botón de la barra inferior (L792), `aria-label="Hide panel"` (L671),
`aria-label="Remove"` (L743), iniciales `RC` y título `Rock Classics` (L749-751).

### «Add to queue» / «Play next»

**OBSERVADO: no existen en ninguno de los dos ficheros.** Búsqueda de
`addToQueue|add to queue|añadir a la cola|playNext|play next` sobre
`Melora UI-UX Design/`: cero resultados en contexto de reproducción.

Los únicos *sheets* de acciones del móvil son `matching` (elegir versión a descargar) y
`playlist` (`'Add to playlist'` / `'Añadir a playlist'`) — `App.dc.html:1344-1363`. Ninguna
acción de contexto añade a la cola. La cola aparece **pre-poblada** en el estado inicial.

**LECTURA MÍA:** por eso el prototipo nunca tuvo que distinguir manual de contexto: no diseñó
el gesto que crea la distinción.

---

## 3. El botón de vaciar («Clear»)

- **Móvil — OBSERVADO: pertenece al encabezado de la pantalla, no a una sección.** Está en la
  barra superior junto al botón «‹» de volver y el título `{{ t.queue }}`
  (`App.dc.html:767`), pastilla `border-radius:99px`, `min-height:36px`, color `#B7BBD0`.
- **Escritorio — OBSERVADO: pertenece a la sección `nextUp`.** Va en la misma fila que el
  encabezado «NEXT UP», alineado a la derecha (`Desktop.dc.html:717-719`), altura 26 px.
- Ambos ejecutan lo mismo: `queue: []` + toast (`App.dc.html:1419`, `Desktop.dc.html:1208`),
  es decir **vacían la lista única completa**. El prototipo no distingue «vaciar lo añadido a
  mano» de «vaciar el contexto».

---

## 4. La tarjeta de «Playing from»

**OBSERVADO: sí existe, en los dos, y en los dos va DEBAJO de la lista (último bloque).**

| | móvil (`App.dc.html:812-822`) | escritorio (`Desktop.dc.html:748-755`) |
|---|---|---|
| posición | tercer y último bloque, bajo `Next up` | último bloque, bajo `Next up` |
| encabezado de sección | **sí**: `{{ t.fromSource }}` en mayúsculas sobre la tarjeta (L813) | **no**; la etiqueta `{{ t.fromSource }}` va **dentro**, como subtítulo bajo el nombre (L752) |
| arte | cuadro 44×44, gradiente, iniciales `RC` | cuadro 38×38, mismo gradiente, `RC` |
| línea 1 | `Rock Classics` | `Rock Classics` |
| línea 2 | `Playlist · joel` | `Playing from` |
| botón | **sí**: `{{ t.open }}` → `{{ goPlaylist }}` (L820) | **sí**: `{{ t.open }}` → `{{ goPlaylist }}` (L754) |

**OBSERVADO:** la fuente del prototipo es una **playlist** (`Rock Classics`), no un álbum, en
los dos ficheros. `goPlaylist` navega a la pantalla de playlist.

**DESCONOCIDO:** qué muestra la tarjeta cuando la fuente es un álbum, un artista, un mix o una
búsqueda. El nombre está *hardcodeado*; no hay ninguna rama por tipo de fuente.

---

## 5. Diferencias móvil / escritorio en esta pantalla

**OBSERVADO:**

| aspecto | móvil | escritorio |
|---|---|---|
| contenedor | **pantalla completa** superpuesta, `z-index:55`, `animation:rise .28s` (`App.dc.html:762-763`) | **panel lateral fijo** de 312 px a la derecha, `background:#0C0E1A`, borde izquierdo (`Desktop.dc.html:666`) |
| cómo se abre | `openQueue` desde el reproductor expandido: icono «≡» (L728) o botón `{{ t.queue }}` (L757). `openQueue` además **cierra el reproductor**: `{ queueOpen: true, playerOpen: false }` (L1413) | `onTogglePanelQueue` desde el «≡» de la barra inferior (L792); alterna el panel y fija `panel:'queue'` (L1194). El botón se **ilumina** cuando la cola está activa (`queueBtnBg`/`queueBtnFg`, L1195-1196) |
| cómo se cierra | botón «‹» → `closeQueue` (L765) | pestaña `Now playing` (vuelve al otro contenido) o «›» → `onClosePanel` (L671) |
| convive con el reproductor | **no**: son excluyentes | **sí**: panel y barra de reproducción visibles a la vez |
| navegación interna | ninguna; es una vista | **dos pestañas** en la cabecera del panel: `[Now playing, Queue]` (`panelTabs`, L1192). Por defecto `panel:'now'`, `panelOpen:true` (L919) |
| título «Queue» | sí, título grande 20 px en la cabecera (L766) | no hay título; el nombre vive en la **pestaña** |
| fila de pista | usa el componente compartido `TrackRow` con `showAlbum:true` (`App.dc.html:805`, `1416`) → muestra álbum y estado de descarga | fila **propia y más compacta**: miniatura 36 px, título, artista, duración (`Desktop.dc.html:735-742`); no reutiliza `TrackRow` |
| tocar una fila | el `TrackRow` compartido trae su propio `onPlay` (no hay `onPlay` específico de cola en los bindings) | `onPlay` explícito por fila (L1205), zona pulsable sólo el bloque central |
| arrastrar para reordenar | asa de 3 líneas, `cursor:grab` (L799-803) | asa de 3 líneas, `cursor:grab` (L730-734) |
| quitar pista | «✕» 36 px, hover rojo (L807) | «✕» 26 px, hover rojo (L743) |
| contador de la sección | **sí**: `queueMeta` = `"3 · Rock Classics"` a la derecha de «NEXT UP» (L789, L1418) | **no hay contador**; ese hueco lo ocupa el botón `Clear` |
| «Now playing» de la cola | incluye **tiempo** `{{ elapsed }} / {{ np.dur }}` (L782) | **sin tiempo** (el tiempo está en la barra inferior) |
| estado vacío | caja 26/18 px padding, `background:#131524`, `max-width:230px` en el subtítulo (L792-795) | caja 20/16 px, `background:rgba(255,255,255,.03)` (L722-725) |
| ubicación de `Clear` | cabecera de pantalla | fila del encabezado `Next up` |
| ecualizador animado | 3 barras `animation:eq` (L774-776) | idéntico, ligeramente menor (L706-708) |

**OBSERVADO (importante para «vacío»):** en los dos, el estado vacío **sustituye sólo la lista**;
los bloques `Now playing` y la tarjeta de fuente siguen renderizándose. El `sc-if queueEmpty`
envuelve únicamente la caja de texto.

---

## 6. Lo que el prototipo NO dice

**El prototipo NO cubre el modelo de dos listas.** No es una copia de nada diseñado: es una
decisión nueva de producto.

Concretamente, **DESCONOCIDO / ausente**:

1. **No hay dos secciones de «a continuación».** Hay una sola, titulada `Next up` / `A
   continuación`. No existe ningún literal `Next in queue`, `Next from`, ni equivalente.
2. **No hay encabezado con nombre de fuente dentro de la lista.** El nombre de la fuente sólo
   aparece en la tarjeta de abajo y, en móvil, en el contador `queueMeta`. No hay un
   «Next from Rock Classics» como separador.
3. **No hay gesto de añadir a la cola** («Add to queue» / «Play next»): ni en los *sheets*, ni
   en las filas, ni en cabeceras de álbum/playlist. Así que el prototipo no representa el
   origen de una pista en la cola.
4. **No hay marca visual por fila** que distinga «añadida a mano» de «viene del contexto».
   Todas las filas son idénticas.
5. **No dice qué hace el aleatorio con la cola.** Existe el botón `onShuffle` y un
   `shuffle: false` en estado (`App.dc.html:1041`), pero ninguna de las dos implementaciones
   del prototipo reordena `queue` al activarlo. El principio de «el aleatorio no toca lo
   manual y sí baraja el contexto» no está representado.
6. **No dice si lo manual tiene prioridad.** El avance es `queueIds[0]` y consume la lista
   única (`Desktop.dc.html:1212`); no hay dos orígenes que priorizar.
7. **No dice qué pasa con `Clear` cuando hay dos listas** (¿vacía sólo lo manual?).
8. **No hay separación de contadores** por lista. El único contador es total.
9. **No cubre fuentes que no sean una playlist** (§4).
10. **El estado vacío asume que el contexto sigue sonando** —«Melora will keep playing from
    Rock Classics when this track ends.»— lo cual **LECTURA MÍA** es exactamente la semántica
    de «Next in queue vacía, el contexto continúa». Es la única pista textual compatible con
    el modelo de dos listas, pero el prototipo no la materializa en estructura: ese texto
    aparece cuando la **lista única** está vacía.

### Consecuencia para el diseño (LECTURA MÍA, no del prototipo)

Partir `Next up` en dos secciones es **una desviación estructural** respecto a los prototipos,
no una implementación de ellos. Lo que sí se puede conservar 1:1 sin inventar nada:

- Los literales existentes: `Queue`/`Cola`, `Clear`/`Vaciar`, `Now playing`/`Reproduciendo`,
  `Playing from`/`Suena desde`, `Nothing queued`/`La cola está vacía`, `Open`/`Abrir`.
- El bloque `Now playing` arriba y la tarjeta de fuente con botón `Open` abajo.
- La posición de `Clear`: cabecera en móvil, fila de sección en escritorio.
- La forma de fila (asa de arrastre + contenido + «✕»), compartida en móvil y compacta en
  escritorio.

Lo que **hace falta decidir fuera del prototipo**: los dos encabezados de sección y su texto,
dónde queda `Clear`, si la tarjeta `Playing from` se mantiene abajo cuando ya hay un
encabezado «Next from \<fuente\>» que repite el nombre (**posible duplicación**), y los dos
estados vacíos (uno por lista) donde hoy hay uno.
