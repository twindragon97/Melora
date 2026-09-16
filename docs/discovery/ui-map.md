# UI map — Melora (móvil y desktop)

Fecha: 2026-09-11 · Fuentes: `Melora UI-UX Design/Melora App.dc.html` (M), `Melora App Desktop.dc.html` (D), `TrackRow.dc.html` (TR). Ambos HTML se leyeron completos.
Leyenda: **O** = observado · **I** = inferido · **?** = desconocido. Evidencia en formato `M:Lx`, `D:Lx`, `TR:Lx`.
Para el inventario de interacciones ver `feature-matrix.md` (CAP-###). Las preguntas están en `open-questions.md` (UI-Q#).

> **Actualización 2026-09-12 — decisión D-41 (sistema de artwork).** Donde este documento describe filas de canciones con un bloque de **dos iniciales**, o portadas como **degradados**, está describiendo un **placeholder del prototipo**, no el diseño deseado. Se debe a una limitación de la herramienta con la que se hicieron los HTML.
> La implementación real muestra **artwork o carátula** en: canciones, álbumes, artistas, playlists, mixes de Last.fm, búsqueda, recomendaciones, cola, historial, biblioteca y reproductor (completo y mini-player). Las iniciales quedan solo como **fallback** cuando no hay artwork, está cargando, falla la descarga o la imagen guardada es inválida.
> Las playlists y los mixes sin portada propia usan un **mosaico determinista** generado, cacheado y servido por MeloraServer a partir de las cuatro primeras canciones con artwork válido. Las imágenes siempre las sirve MeloraServer, nunca se piden directamente a YouTube Music desde el cliente.
> Detalle completo en `open-questions.md` §0, D-41.

## 0. Cómo están construidos los prototipos (O)

- Cada prototipo es una sola máquina de estados. La pantalla activa es `state.screen` (M:L1037, D:L919) y no hay URLs ni router. Los "IDs de ruta" de este documento son los valores de `screen` del prototipo. Los nombres definitivos de ruta en Flutter están por decidir.
- Las pantallas se muestran u ocultan con `<sc-if value="{{ isX }}">`, y las listas se generan con `<sc-for>`.
- La navegación no guarda historial. En el móvil, `goBack` siempre lleva a `home` (M:L1455), y las subpantallas de perfil vuelven a `profile` (M:L1442, L623, L658). En el desktop, "Atrás" también lleva a `home` y "Adelante" no hace nada (D:L1126). → UI-Q13.

---

## 1. Móvil (`Melora App.dc.html`)

### 1.1 Shell (O)

| Región | Evidencia | Nota |
|---|---|---|
| Marco de dispositivo 393×830 y status bar simulada "9:41" | M:L29-38 | Solo del prototipo |
| Área de contenido con scroll | M:L40 | — |
| Mini-player (z30), encima de la bottom nav | M:L692-705 | Visible si hay pista en reproducción, el reproductor está cerrado y la pantalla no es de autenticación (M:L1404) |
| Bottom nav (z31), 5 pestañas | M:L707-721 | Oculta en splash, server y login (M:L1405) |
| Reproductor completo (z50) | M:L723-760 | Overlay |
| Cola (z55) | M:L762-825 | Overlay |
| Bottom sheet (z60): `matching` o `playlist` | M:L827-845 | Se cierra al tocar fuera (M:L828, L1432) |
| Toast (z70) | M:L847-852 | 2,6 s (M:L1085) |
| Indicador de inicio (z80) | M:L854 | Solo del prototipo |
| Rail externo con título, idiomas y 15 accesos directos | M:L859-876, L1153, L1506 | **Solo del prototipo**; no implementar |

### 1.2 Pantallas

| `screen` | Pantalla | Contenido principal (O) | Entradas | Salidas | Evidencia |
|---|---|---|---|---|---|
| `splash` | Splash | Logo, "Melora", tagline, barras animadas | Arranque | Automáticamente a `server` a los 2,2 s | M:L41-56, L1051 |
| `server` | Conexión al servidor | Título "Connect to your server", URL (texto fijo), mensaje de estado, botón Connect/Connecting…/Continue/Try again, "or", "Scan QR code", chips de demo | Splash, "Change" en login, fila "Server" del perfil | Connect (con estado ok o auth) → `login` | M:L58-92, L1374-1383 |
| `login` | Inicio de sesión | Chip "music.melora.io · Online", Username, Password + "Show", "Remember this device", "Sign in", Server "Change" | `server`, Sign out | Sign in → `home`; Change → `server` | M:L94-127, L1384-1389 |
| `home` | Inicio (pestaña) | Saludo + avatar; Recently played; Made for you ("Only yours"); Quick picks; "Because you played AC/DC" (condicional); Your playlists | Login, nav, estado vacío de favoritos | Avatar → `profile`; tarjetas → `album`; mixes y playlists → `playlist` | M:L129-218, L1391-1403 |
| `search` | Buscar (pestaña) | Campo; chips All/Songs/Artists/Albums; en reposo: Recent searches y Browse; con resultados: "On your server" y "Not on your server yet" | Nav, estado vacío de descargas | Tiles de Browse → `playlist` | M:L220-284, L1443-1452 |
| `downloads` | Descargas (pestaña) | Chip "Saved to your server, not your phone"; estado vacío o grupos Downloading/Queued/Failed; nota del servidor | Nav | Estado vacío → `search` | M:L286-321, L1453-1454 |
| `album` · `artist` · `playlist` | Detalle (plantilla común `isDetail`) | Hero con Play, Shuffle y "Download all"; tarjeta de stats (playlist); pistas; Albums y Similar artists (artist) | Home, Library, tiles de Browse, "Open" de la cola, tarjetas de artista | Atrás → `home` (siempre); tarjeta de álbum → `album`; similar → `artist` | M:L323-394, L1162-1187 |
| `library` | Biblioteca (pestaña) | "Your library" + "Only yours"; filas Liked songs, History, Your playlists, Albums, Artists; grid "Recently added" | Nav | `favorites`, `history`, `playlist`, `album`, `artist` | M:L396-427, L1457-1464 |
| `favorites` · `history` | Lista (plantilla `isList`) | Atrás, título, badge "Only you can see this", estado vacío (favoritos) o grupos por día | Library | Atrás → `home`; estado vacío → `home` | M:L429-458, L1188-1202 |
| `profile` | Perfil (pestaña) | Avatar, "joel", "Listener since 2023 · 12,480 tracks"; tarjeta del servidor con stats; bloque de administración (si `isAdmin`); 10 filas | Nav, avatar de Home, Atrás desde sub/settings/lastfm | `sub`, `lastfm`, `settings`, `server` | M:L460-520, L1465-1485 |
| `sub` | Subvista genérica de perfil o administración | Título, badge Admin, avatar, stats, barra de disco, secciones de filas (toggle, valor, etiqueta) y botón de acción | Filas del perfil y de administración | Atrás → `profile` | M:L522-618, L1209-1341 |
| `settings` | Ajustes | Grupos Playback, Downloads y General; "Sign out" | Perfil | Atrás → `profile`; Sign out → `login` | M:L620-653, L1486-1491 |
| `lastfm` | Last.fm | Tarjeta de estado con ventajas y Connect/Disconnect; "Recently scrobbled" | Perfil | Atrás → `profile` | M:L655-682, L1492-1505 |
| *(placeholder)* | "This screen is next in the build" | Pantalla de reserva para un `screen` desconocido. No se llega desde la UI | — | — | M:L684-689, L1369 |

**Subvistas de `sub`** (O, M:L1209-1340). Las de usuario son `editProfile`, `account`, `appearance`, `notifs`, `privacy`, `device` y `help`, y se abren desde las filas del perfil (M:L1474-1485). Las de administración son `admUsers`, `admQueue`, `admLibrary`, `admStorage` y `admSources`, y se abren desde las filas de administración (M:L1467-1473). Las filas "Last.fm", "Settings" y "Server" del perfil van a pantallas propias.

### 1.3 Overlays (O)

| Overlay | Controles | Evidencia |
|---|---|---|
| Mini-player | Tocar abre el reproductor; ♥; play/pause; barra de progreso de 3 px | M:L692-705 |
| Reproductor completo | ⌄ (cierra), "Now playing", ≡ (cola), portada, título/artista, ♥, progreso con thumb, tiempos, shuffle, anterior, play, siguiente, repeat, "Add to playlist", "Queue" | M:L723-760, L1412-1431 |
| Cola | Atrás, "Clear", Now playing, "Next up" (asa de arrastre, fila, ✕), "Playing from Rock Classics" + "Open" | M:L762-825 |
| Sheet `matching` | "We found several versions": 3 candidatos con % de coincidencia | M:L1345-1353 |
| Sheet `playlist` | "Add to playlist": Gym, Rock Classics y Late Night, todas marcadas "private" | M:L1354-1362 |
| Toast | Mensaje de confirmación o de estado | M:L847-852 |

### 1.4 Grafo de navegación (móvil)

```mermaid
flowchart LR
  splash -->|auto 2,2 s| server
  server -->|Connect ok/auth| login
  login -->|Change| server
  login -->|Sign in| home
  home -->|avatar| profile
  home -->|recent / reco| album
  home -->|mixes / playlists| playlist
  search -->|browse tile| playlist
  downloads -->|empty: Find music| search
  library --> favorites
  library --> history
  library --> playlist
  library --> album
  library --> artist
  artist -->|album card| album
  artist -->|similar| artist
  album -->|back| home
  artist -->|back| home
  playlist -->|back| home
  favorites -->|back / empty| home
  history -->|back| home
  profile --> sub
  profile --> lastfm
  profile --> settings
  profile -->|Server| server
  sub -->|back| profile
  lastfm -->|back| profile
  settings -->|back| profile
  settings -->|Sign out| login
```

Aristas globales (O): desde cualquier pantalla posterior al login, la bottom nav lleva a home, search, library, downloads y profile. El mini-player abre el reproductor. El reproductor abre la cola y el sheet `playlist`. En la cola, "Open" lleva a `playlist`. Pulsar "Download" en la pista "thunder", o "Download all" en cualquier detalle, abre el sheet `matching`.

---

## 2. Desktop (`Melora App Desktop.dc.html`)

### 2.1 Shell (O)

| Región | Evidencia | Nota |
|---|---|---|
| Stage de 1440 × 820-980 escalado entre 0,42 y 1 | D:L25-28, L931-937 | Solo del prototipo. El tamaño mínimo real de ventana está por decidir → UI-Q21 |
| Barra de título: semáforos de macOS, ‹ ›, campo de búsqueda con ⌘K, chips EN/ES, píldora "N · downloads", avatar | D:L30-58 | → UI-Q22, UI-Q24 |
| Sidebar izquierdo de 250 px: logo, navegación, "Your playlists" + "+", lista de playlists, tarjeta del servidor | D:L62-107 | — |
| Área principal con scroll | D:L109-663 | — |
| Panel derecho de 312 px con pestañas Now playing/Queue y botón › para ocultarlo | D:L665-760 | Abierto por defecto (D:L919) |
| Barra de reproducción inferior en rejilla de 3 columnas | D:L763-800 | Siempre visible |
| Modal centrado (`matching`) | D:L805-827 | Tiene "Cancel" |
| Toast | D:L829-834 | — |

### 2.2 Pantallas

| `screen` | Pantalla | Contenido principal (O) | Entradas | Salidas | Evidencia |
|---|---|---|---|---|---|
| `home` | Inicio | Saludo + "Resume listening"; grid de 6 accesos rápidos; Made for you (4 mixes); Quick picks (tabla numerada) y Recently played (grid de 2 columnas) | Arranque, sidebar, Atrás | Accesos rápidos y recientes → `album`; mixes → `playlist` | D:L112-222, L1156-1165 |
| `search` | Buscar | Encabezado "Search" o "Results for “thunderstruck”"; chips; en reposo: recientes y Browse en 2 columnas; resultados en tabla (local y externa) | Campo de la barra de título, sidebar, estado vacío de descargas | Tiles → `playlist` | D:L224-341, L1127-1138 |
| `downloads` | Descargas | "Pause all"/"Resume all", "Clear finished"; 4 tarjetas de stats; estado vacío; grupos con Retry/Download y ✕ Cancelar; nota del servidor | Sidebar, píldora de la barra de título | Estado vacío → `search` | D:L343-420, L1166-1176 |
| `album` · `artist` · `playlist` | Detalle (`isDetail`) | Hero de 196 px con Play, Shuffle y "Download all"; stats (playlist); tabla #/Title/Album/State/Time; Albums y Similar (artist) | Home, sidebar (Playlist y lista de playlists), biblioteca, "Go to artist", "Open" de la cola | Álbum → `album`; similar → `artist` | D:L422-543, L1066-1091 |
| `library` | Biblioteca | "Your library" + "Only yours"; pestañas Albums, Artists, Liked songs, History (grid o lista) | Sidebar | Grid → `album` / `artist` | D:L545-611, L1092-1102, L1178-1182 |
| `settings` | Ajustes | Tarjeta de perfil con stats del servidor; grupos Playback, Downloads, Desktop y Server; "Sign out" | Sidebar, avatar | — | D:L613-661, L1184-1190 |

**No existen en desktop (O):** splash, server, login, profile, las subvistas de perfil y de administración, `lastfm`, y `favorites`/`history` como pantallas (en desktop son pestañas de la biblioteca). → UI-Q18, UI-Q19, UI-Q16.

### 2.3 Paneles y overlays (O)

| Elemento | Controles | Evidencia |
|---|---|---|
| Panel Now playing | Portada, título/artista, ♥, ficha (Format, File size, Added, Your plays), "Go to artist" | D:L675-698, L1197-1202 |
| Panel Queue | Now playing, "Next up" + "Clear", filas con asa, clic para reproducir, ✕; "Playing from" + "Open" | D:L700-757 |
| Barra inferior | Info + ♥; shuffle, anterior, play, siguiente, repeat; seek por clic; badge de calidad; ≡ (abre o cierra el panel en Queue); mute; volumen | D:L763-800, L1209-1220 |
| Modal `matching` | 3 candidatos con % de coincidencia y "Cancel" | D:L805-827, L1105-1114, L1223 |

### 2.4 Grafo de navegación (desktop)

```mermaid
flowchart LR
  start((arranque)) --> home
  sidebar[Sidebar] --> home
  sidebar --> search
  sidebar --> downloads
  sidebar --> library
  sidebar -->|Playlist / lista| playlist
  sidebar --> settings
  titlebar[Barra de título] -->|campo búsqueda| search
  titlebar -->|píldora descargas| downloads
  titlebar -->|avatar| settings
  titlebar -->|Atrás| home
  home -->|shortcuts / recent| album
  home -->|mixes| playlist
  search -->|browse tile| playlist
  downloads -->|empty| search
  library -->|tab Albums| album
  library -->|tab Artists| artist
  artist -->|album card| album
  artist -->|similar| artist
  panel[Panel derecho] -->|Go to artist| artist
  panel -->|Queue Open| playlist
```

---

## 3. Componentes compartidos (candidatos al design system)

| Componente | Móvil | Desktop | Evidencia |
|---|---|---|---|
| **Fila de pista con estados** | `TrackRow` importado con `dc-import`; compacto: portada 48 px, título, artista + etiqueta de estado, barra de progreso, valor a la derecha, botón de acción | Reimplementada en línea como fila de tabla con columnas: número, título/artista, álbum, estado (chip o barra), duración, acción o ♥, ✕ | TR:L10-57; D:L156, L267, L300, L386, L463, L583 |
| Contrato de props de la fila (O) | id, title, artist, initials, grad, isFav, isNowPlaying, titleColor, dim, stateLabel, stateColor, isDown, pct, meta, right, action, actionBg, onAction, onTap | Añade n, album, dur, chip, chipFg/chipBg, dlMeta, barBg, noAction, onCancel, onFav, favGlyph/favColor | M:L1125-1141; D:L1025-1048 |
| Chip de estado + barra de descarga | Etiqueta con punto de color | Chip con fondo | TR:L35-48; D:L184-186, L396-402 |
| Ecualizador "reproduciendo" | Sí | Sí | TR:L18-24; D:L160-166 |
| Tarjeta cuadrada de álbum | 126-150 px | Grid adaptable | M:L143, L370, L418; D:L207, L518, L560 |
| Acceso rápido horizontal | — | Sí | D:L124-130 |
| Tarjeta de mix con badge | 212×238 | Grid de 216 px de alto | M:L164-169; D:L141-146 |
| Tarjeta de playlist / ítem de playlist en el sidebar | Tarjeta | Ítem de lista | M:L207-213; D:L89-95 |
| Tarjeta circular de artista | 96 px | 108 px | M:L385-388; D:L533-536 |
| Hero de detalle | 128 px + botones | 196 px + botones con texto | M:L325-344; D:L424-442 |
| Encabezado de sección + etiqueta "Only yours" | Sí | Sí | M:L158-161; D:L135-138 |
| Chips (filtro, idioma, pestaña) | Sí | Sí | M:L233, L866; D:L51, L230, L553 |
| Grupo de ajustes (tarjeta con filas: label, sub, toggle, valor, etiqueta) | Sí | Sí | M:L585-610, L629-648; D:L636-655 |
| Toggle 44×26 | Sí | Sí | M:L601, L639; D:L646 |
| Estado vacío (icono en tile + título + texto + CTA con degradado) | Sí | Sí | M:L296-303, L440-445; D:L368-375 |
| Lista de cola con asa + ✕ | Sí | Sí | M:L797-809; D:L728-745 |
| Tarjeta "Playing from" | Sí | Sí | M:L814-821; D:L748-755 |
| Diálogo de opciones (initials, title, sub, tag) | Bottom sheet | Modal | M:L827-845; D:L805-827 |
| Toast | Sí | Sí | M:L848-851; D:L830-833 |
| Badge contador en la navegación | Sí | Sí | M:L713-715; D:L73-75 |
| Botones: primario con degradado, secundario "ghost", destructivo | Sí | Sí | M:L80, L82, L651; D:L119, L353, L659 |

## 4. Tokens visuales observados (O; los detalles finos siguen en el HTML)

- **Tipografía:** Plus Jakarta Sans 400-800. Títulos de pantalla de 23-25 px en móvil y 28-30 px en desktop; hero de detalle en desktop a 46 px (D:L433).
- **Fondos:** página `#07080F`, app `#0A0B14`, cromo desktop `#0C0E1A`, superficie `#131524`, elevada `#1C1F33`, hundida `#0F111E`.
- **Texto:** `#F3F4FA`, `#E6E8F2`, `#B7BBD0`, `#8E93AE`, `#6F748F`, `#4E5372`.
- **Acentos:** azul `#2E7BFF`/`#7FB0FF`, violeta `#8B3DFF`/`#C08BFF`, rosa `#FF2D87`/`#FF7FB8`, cian `#00C2FF`. Semánticos: éxito `#35D6A4`, aviso `#FFB238`/`#FFC46B`, error `#FF4D5E`/`#FF8A95`/`#FF6B7A`.
- **Degradado primario:** en móvil `#2E7BFF → #8B3DFF → #FF2D87` (M:L80). En desktop se usa sobre todo `#00C2FF → #8B3DFF → #FF2D87` (D:L119, L845). El móvil también usa el cian en algunos CTA (M:L302, L340). → divergencia visual menor.
- **Radios:** píldora 99 px; tarjetas de 16-22 px en móvil y 12-16 px en desktop; filas de 14 px (M) y 10-11 px (D).
- **Animaciones:** `eq` (ecualizador), `rise` (entrada), `glow` (barras del splash, M:L52). Las keyframes `shimmer` y `spin` están definidas pero no se usan (M:L19, L22).
- **Scrollbar:** oculto en móvil (M:L17) y estilizado en desktop (D:L17-19).

## 5. Datos simulados (O)

- **Catálogo:** 10 pistas de AC/DC, Metallica, Guns N' Roses, Led Zeppelin y Queen (M:L890-901, D:L848-859).
- **Estados iniciales:** thunder UNAVAILABLE, welcome QUEUED, rhapsody FAILED y el resto AVAILABLE (M:L1038, D:L920).
- **Playlists:** Gym (24), Rock Classics (28), Late Night (16) (M:L1399-1403, D:L1150-1154). El detalle de Rock Classics dice "6 songs" (M:L1182, D:L1086): es una incoherencia del mock, no un requisito.
- **Usuarios** (admin): joel (Owner), marta (Admin), luis (Listener), ana (Invited), con emails `@melora.io` (M:L1273-1276).
- **Servidor:** music.melora.io, v1.6 / 1.6.2, 12,480 tracks, 186 albums, 1.2 TB (M:L919, L1267, L1465).

## 6. Elementos solo del prototipo (no implementar salvo decisión)

- **Móvil:** rail de accesos directos e idiomas (M:L859-876); chips "Try a connection state" (M:L84-89, L1375); marco de dispositivo, status bar e indicador de inicio (M:L29-38, L854); editor de la prop `isAdmin` (M:L879).
- **Desktop:** escalado del stage (D:L25-28, L931-937).
- **Ambiguos:** los semáforos de macOS (D:L31-35, → UI-Q22) y los chips de idioma de la barra de título (D:L50-52, → UI-Q24).
