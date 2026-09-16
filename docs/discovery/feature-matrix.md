# Feature matrix — inventario de interacciones (sección 3)

Fecha: 2026-09-11 · Fuentes: `M:Lx` = `Melora App.dc.html`, `D:Lx` = `Melora App Desktop.dc.html`, `TR:Lx` = `TrackRow.dc.html`.

**Leyenda**
- **Plat.:** M = móvil · D = desktop · M+D = ambos · — = ninguno.
- **Estado:** `clear` · `ambiguous` · `missing backend contract` (la intención de la UI es clara pero falta un contrato de servidor) · `future` · `unsupported/unknown` (no detectado o desconocido).
- **Resultado esperado:** **O:** lo que hace el prototipo · **I:** comportamiento de producción inferido · **?:** desconocido. "→ UI-Q#" remite a `open-questions.md`.
- Los IDs CAP-### son estables. No renumerar; si hay que añadir, se añade al final.
- Nada relacionado con Spotify, adquisición o deduplicación se da por supuesto. Esos puntos aparecen marcados como **pendiente de cruce con Downtify**.

> **Actualización 2026-09-12 — decisión D-41 (sistema de artwork).** Toda fila que describa carátulas como **degradado con dos iniciales** documenta un **placeholder del prototipo**, no una decisión de diseño: fue una limitación de la herramienta.
> Implementación real: **mostrar artwork o carátula** en canciones, álbumes, artistas, playlists, mixes de Last.fm, búsqueda, recomendaciones, cola, historial, biblioteca y reproductor. Las iniciales solo son **fallback** cuando no hay imagen, está cargando, falla o es inválida.
> El artwork es parte de los metadatos y **no depende de que el audio esté descargado** (estado válido: metadatos sí, artwork sí, audio no). Lo sirve siempre MeloraServer, con deduplicación por recurso `Artwork` compartido entre las pistas de un mismo álbum. Playlists y mixes sin portada propia usan un mosaico determinista generado y cacheado en el servidor.
> Detalle completo en `open-questions.md` §0, D-41.

## A. Onboarding y autenticación

| ID | Plat. | Pantalla/ruta | Componente/control | Acción | Resultado esperado | Datos necesarios | Backend futuro | Estado | Evidencia |
|---|---|---|---|---|---|---|---|---|---|
| CAP-001 | M | splash | Splash (logo, tagline, barras) | Ninguna | O: pasa a `server` a los 2,2 s. I: el destino debería depender de si hay sesión guardada | Sesión local | — | clear | M:L41-56, L1051 |
| CAP-002 | M | server | "Server URL" + Connect | Introducir URL y pulsar | O: la URL es texto fijo; pasa a `connecting` y a los 1,2 s a `ok`; con ok o auth → login. I: campo editable con validación | URL | Endpoint público de descubrimiento y versión | missing backend contract | M:L66-80, L1378-1382 |
| CAP-003 | M | server | Mensaje de estado de conexión | — | O: 5 estados: connecting, ok ("Server found · 12,480 tracks · version 1.6"), offline, invalid ("expects … version 1.4 or newer") y auth ("asks every device to sign in"). El texto del botón cambia en cada uno. → UI-Q26, UI-Q32 | Versión, recuento, si requiere auth | Handshake y compatibilidad | missing backend contract | M:L70-78, L915-919, L1152, L1374 |
| CAP-004 | M | server | "Scan QR code" | Pulsar | O: solo un toast: "Point the camera at the QR in your Melora dashboard". ?: qué contiene el QR y qué es el "dashboard" → UI-Q34, UI-Q65 | Cámara, contenido del QR | ¿Emparejamiento? | ambiguous | M:L82, L1383 |
| CAP-005 | M | login | Usuario + contraseña + "Sign in" | Rellenar y pulsar | O: "joel"/•••• fijos; entra en home sin validar. I: autenticación real con access y refresh tokens | Credenciales | Login y tokens | missing backend contract | M:L104-121, L1384 |
| CAP-006 | M | login | "Show" | Pulsar | O: texto sin handler. I: mostrar u ocultar la contraseña | — | — | clear | M:L113 |
| CAP-007 | M | login | "Remember this device" | Toggle | O: marca o desmarca la casilla. ?: qué significa (persistencia del refresh token) → UI-Q33 | Preferencia | Política de sesión | ambiguous | M:L117-120, L1386-1389 |
| CAP-008 | M+D | login, profile / settings | Cambiar servidor | Pulsar "Change" o la fila "Server" | O: en M abre `server`; en D muestra un toast. ?: qué pasa con la sesión anterior → UI-Q18 | — | — | ambiguous | M:L124, L1483; D:L1188 |
| CAP-009 | M+D | settings | "Sign out" | Pulsar | O: en M → login; en D solo un toast. I: revocar el refresh token del dispositivo | Sesión | Revocación | missing backend contract | M:L651, L1491; D:L659, L1190 |
| CAP-010 | D | — | Onboarding en desktop | — | O: no existe; el desktop arranca en home con una pista sonando → UI-Q18 | — | Igual que CAP-002 y CAP-005 | unsupported/unknown | D:L919-922 |

## B. Shell y navegación

| ID | Plat. | Pantalla/ruta | Componente/control | Acción | Resultado esperado | Datos necesarios | Backend futuro | Estado | Evidencia |
|---|---|---|---|---|---|---|---|---|---|
| CAP-011 | M | global | Bottom nav: Home, Search, Library, Downloads, Profile | Tocar | O: navega; la pestaña activa se rellena con el degradado; Downloads muestra un badge con activas + en cola | Nº de jobs | Contador de jobs | clear | M:L707-721, L1203, L1406-1411 |
| CAP-012 | D | sidebar | Home, Search, Downloads (contador), Your library, Playlist, Settings | Clic | O: navega. "Playlist" abre siempre Rock Classics → UI-Q20 | Nº de jobs | — | ambiguous | D:L68-78, L1143-1149 |
| CAP-013 | D | barra de título | ‹ Atrás / › Adelante | Clic | O: Atrás lleva a home; Adelante no hace nada. I: historial de navegación → UI-Q13 | Pila de navegación | — | ambiguous | D:L37-38, L1126 |
| CAP-014 | D | barra de título | Búsqueda global con hint ⌘K | Clic / atajo | O: el clic abre `search`; ✕ limpia. I: ⌘K pone el foco en el campo | — | Búsqueda | clear | D:L40-47, L1130-1133, L1187 |
| CAP-015 | D | barra de título | Píldora "N · downloads" | Clic | O: abre downloads; N = activas + en cola | Nº de jobs | Contador | clear | D:L53-55, L1140 |
| CAP-016 | M+D | home / barra de título | Avatar "J" | Tocar / clic | O: en M → profile; en D → settings | Avatar | Perfil | clear | M:L136; D:L56, L1141 |
| CAP-017 | D | sidebar | "Your playlists" + lista | Clic | O: todas las filas abren la misma playlist simulada | Playlists del usuario | CRUD de playlists | missing backend contract | D:L82-98, L1150-1154 |
| CAP-018 | M+D | sidebar D / profile M / settings D | Tarjeta del servidor (online, host, stats) | — | O: D "Library, downloads and history live on your server."; stats 12,480 tracks / 186 albums / 1.2 TB | Salud y stats | Health y stats | missing backend contract | D:L100-106, L864, L623-630; M:L469-484, L1465 |
| CAP-019 | M+D | global | Toast | — | O: confirma acciones y dura 2,6 s | — | — | clear | M:L847-852, L1085; D:L829-834, L979 |
| CAP-020 | M+D | appearance/settings; barra de título D | Idioma EN/ES | Tocar | O: cambia el idioma de toda la UI → UI-Q24 | Preferencia | ¿Preferencia sincronizada? | clear | M:L1235, L1489; D:L50-52, L1139, L1188 |
| CAP-021 | D | panel derecho | Pestañas Now playing / Queue + › ocultar | Clic | O: cambia de pestaña; › cierra el panel; el botón ≡ de la barra lo reabre en Queue → UI-Q25 | — | — | clear | D:L665-672, L1191-1196 |
| CAP-022 | M+D | fuera de la app | Elementos del prototipo (rail, chips de estados de demo, marco, escalado) | — | O: herramientas de demo. I: no implementar | — | — | unsupported/unknown | M:L29-38, L84-89, L859-876; D:L25-28, L931-937 |

## C. Home

| ID | Plat. | Pantalla/ruta | Componente/control | Acción | Resultado esperado | Datos necesarios | Backend futuro | Estado | Evidencia |
|---|---|---|---|---|---|---|---|---|---|
| CAP-023 | M+D | home | Saludo ("Good evening", "Ready when you are, Joel") | — | O: texto fijo. I: según la hora local y el nombre visible | Nombre visible | Perfil | clear | M:L131-135, L909; D:L114-118, L862 |
| CAP-024 | M+D | home | Recently played (carrusel en M, grid de 2 columnas en D) | Tocar | O: abre `album` | Historial del usuario | Historial | missing backend contract | M:L139-155, L1391; D:L203-219, L1165 |
| CAP-025 | M+D | home | "Made for you" ("Only yours"). M tiene 2 mixes: Daily mix 1 y Melora radio. D añade "Rediscover · Deep Cuts" y "Fresh · Just Landed — Downloaded this week" | Tocar | O: abre `playlist` (siempre la plantilla de Rock Classics). ?: qué es un mix → UI-Q8, UI-Q60 | Recomendaciones por usuario | Generación de mixes | ambiguous | M:L157-172, L1392-1395; D:L134-149, L1158-1163 |
| CAP-026 | M+D | home | Quick picks | Tocar fila / acción | O: 4 filas en M; 5 filas numeradas en D; el tap se comporta como en CAP-043. ?: cómo se eligen las pistas | Selección + estados | Recomendaciones | ambiguous | M:L174-179, L1396; D:L151-201, L1164 |
| CAP-027 | M | home | "Because you played AC/DC" + badge "New" | — | O: aparece tras reproducir, tras elegir una versión o tras conectar Last.fm → UI-Q9 | Historial / Last.fm | Recomendaciones | ambiguous | M:L181-201, L1102, L1116, L1505 |
| CAP-028 | M | home | Your playlists (carrusel) | Tocar | O: abre `playlist` | Playlists | CRUD de playlists | missing backend contract | M:L203-216, L1399-1403 |
| CAP-029 | D | home | "Resume listening" | Clic | O: `isPlaying = true`. I: retomar la última sesión | Estado de reproducción persistido | ¿Sincronización de reproducción? | ambiguous | D:L119, L1156 |
| CAP-030 | D | home | Grid de 6 accesos rápidos | Clic | O: abre `album`. ?: criterio de selección | — | — | ambiguous | D:L122-132, L1157 |

## D. Búsqueda

| ID | Plat. | Pantalla/ruta | Componente/control | Acción | Resultado esperado | Datos necesarios | Backend futuro | Estado | Evidencia |
|---|---|---|---|---|---|---|---|---|---|
| CAP-031 | M+D | search | Campo de búsqueda | Escribir | O: al tocarlo aparecen resultados de la consulta fija "thunderstruck"; no se puede escribir. I: búsqueda al teclear | Consulta | Búsqueda local + externa | missing backend contract | M:L224-230, L1443-1446; D:L40-47, L1127-1132 |
| CAP-032 | M+D | search | Chips All/Songs/Artists/Albums | Tocar | O: en M no hacen nada (siempre activo "All", M:L1448); en D muestran los resultados. I: filtrar por tipo. No hay diseño de resultados de artistas ni de álbumes | Tipo | Búsqueda por tipo | ambiguous | M:L231-235, L1448; D:L228-232, L1134 |
| CAP-033 | M+D | search (reposo) | Recent searches | Tocar | O: muestra resultados | Búsquedas del usuario | Persistencia | missing backend contract | M:L241-247, L1449; D:L237-246, L1135 |
| CAP-034 | M+D | search (reposo) | Browse: Rock, Metal, Classics, Live, Acoustic, Your mix | Tocar | O: abre `playlist`. ?: ¿géneros o categorías? → UI-Q8 | Taxonomía | Géneros | ambiguous | M:L249-256, L1450; D:L247-254, L1136 |
| CAP-035 | M+D | search (resultados) | "On your server" | Tocar fila | O: reproduce | Catálogo del servidor | Búsqueda en el catálogo compartido | missing backend contract | M:L262-270, L1451; D:L260-290, L1137 |
| CAP-036 | M+D | search (resultados) | "Not on your server yet" + "Download" | Tocar Download | O: "Melora found these elsewhere. Download one and it lands on your server for good"; inicia la descarga o abre el selector. Proveedor **pendiente de cruce con Downtify** → UI-Q40 | Resultados externos con IDs | Búsqueda externa | missing backend contract | M:L271-280, L924, L1452; D:L292-337, L868, L1138 |
| CAP-037 | M+D | search | ✕ limpiar | Tocar | O: vuelve al estado de reposo | — | — | clear | M:L227-229, L1447; D:L43-45, L1133 |

## E. Estados y acciones de pista

| ID | Plat. | Pantalla/ruta | Componente/control | Acción | Resultado esperado | Datos necesarios | Backend futuro | Estado | Evidencia |
|---|---|---|---|---|---|---|---|---|---|
| CAP-038 | M+D | todas las listas | Indicador de estado de pista | — | O: AVAILABLE (duración); DOWNLOADING (barra + %); QUEUED (M "#pos", D chip); FAILED (atenuada + Retry); UNAVAILABLE ("Not on your server" + Download). AWAITING ("Needs your pick") solo existe como texto y color en M; nunca se asigna → UI-Q41 | Disponibilidad global + job | Estado de job por pista | missing backend contract | TR:L15-56; M:L913, L1119-1141; D:L1015-1048 |
| CAP-039 | M+D | filas | "Download" | Tocar | O: si ya hay una descarga activa → QUEUED; si no → DOWNLOADING; toast. Deduplicación **pendiente de cruce con Downtify** → UI-Q49 | ID externo | Job de adquisición | missing backend contract | M:L1087-1097; D:L981-992 |
| CAP-040 | M+D | sheet M / modal D | "We found several versions": 98 % "Official Audio · 320 kbps", 74 % "Live at River Plate", 81 % "Remastered 2020" | Elegir | O: solo aparece para "thunder"; al elegir empieza la descarga. ?: cuándo debe aparecer. **Pendiente de cruce con Downtify** → UI-Q41 | Candidatos + score | Matching | ambiguous | M:L1345-1353, L1098-1105, L1434; D:L805-827, L1105-1114, L1223 |
| CAP-041 | M+D | filas | "Try again" / "Retry" en FAILED | Tocar | O: vuelve a encolar | Job | Reintento | missing backend contract | M:L1137; D:L1040 |
| CAP-042 | D | downloads | ✕ Cancelar | Clic | O: el estado pasa a UNAVAILABLE → UI-Q50 | Job | Cancelación | missing backend contract | D:L407, L993-1000 |
| CAP-043 | M+D | filas | Tocar una fila | Tocar / clic | O: si está AVAILABLE, reproduce. Si no: en M sale un toast con el estado; en D empieza la descarga o se abre el selector → UI-Q4 | Estado | — | ambiguous | M:L1115, L1139; D:L1011, L1044 |
| CAP-044 | M+D | reproductor; filas D | Like ♥/♡ | Tocar | O: añade o quita de Liked Songs + toast. En M solo desde el mini-player y el reproductor; las filas muestran un punto rosa. En D también en filas, barra y panel → UI-Q6 | Likes | Likes privados | missing backend contract | M:L700, L739, L1106-1112, TR:L29-31; D:L195, L285, L506, L601, L686, L770, L1001-1008 |
| CAP-045 | M+D | filas | Ecualizador animado + título en azul | — | O: marca la pista en reproducción | Pista actual | — | clear | TR:L18-24; M:L1132; D:L160-166, L470-476 |

## F. Descargas

| ID | Plat. | Pantalla/ruta | Componente/control | Acción | Resultado esperado | Datos necesarios | Backend futuro | Estado | Evidencia |
|---|---|---|---|---|---|---|---|---|---|
| CAP-046 | M+D | downloads | Grupos Downloading / Queued / Failed con recuento | — | O: la simulación descarga de una en una. ?: ¿jobs del usuario o del servidor? → UI-Q49 | Jobs | Listado de jobs | missing backend contract | M:L305-315, L1055-1081, L1158-1161, L1454; D:L378-413, L945-975, L1172 |
| CAP-047 | M+D | downloads | Estado vacío + "Find music" | Tocar | O: abre `search` | — | — | clear | M:L295-304; D:L367-376 |
| CAP-048 | D | downloads | "Pause all" / "Resume all" | Clic | O: congela todo el progreso. ?: ¿solo del usuario o global? → UI-Q50 | — | Control de cola | ambiguous | D:L353, L948, L1174-1175 |
| CAP-049 | D | downloads | "Clear finished" | Clic | O: solo un toast; no existe un grupo de terminadas → UI-Q55 | Historial de jobs | — | ambiguous | D:L354, L1176 |
| CAP-050 | D | downloads | Tarjetas: Downloading, Queued, Speed "3.2 MB/s", Server free space "812 GB" | — | O: métricas | Stats de jobs y disco | Métricas | missing backend contract | D:L358-365, L1166-1171 |
| CAP-051 | M+D | filas | Progreso: M "x MB / 10.4 MB · 3.2 MB/s · ETA ns"; D "x / 10.4 MB · p%" | — | O: simulado en tiempo real → UI-Q27 | Progreso en vivo | Canal de progreso | missing backend contract | M:L1135, TR:L41-48; D:L396-398, L1038 |
| CAP-052 | M+D | global | Aviso al completar ("On your server · Title") | — | O: toast. Los ajustes contemplan notificaciones → UI-Q28 | Evento | Eventos | missing backend contract | M:L1071-1072; D:L963-968 |
| CAP-053 | M+D | downloads | "Saved to your server, not your phone/computer" · "Every device … plays them straight away. No re-downloading" | — | O: texto. I: el asset queda en el servidor y es compartido. Contradice CAP-099 → UI-Q48 | — | — | clear | M:L290-293, L316-319, L925-927; D:L348-350, L415-418, L869-872 |

## G. Páginas de detalle

| ID | Plat. | Pantalla/ruta | Componente/control | Acción | Resultado esperado | Datos necesarios | Backend futuro | Estado | Evidencia |
|---|---|---|---|---|---|---|---|---|---|
| CAP-054 | M+D | album | Hero ("Album", "AC/DC · 1980 · 10 songs · 42 min") + pistas | — | O: M lista 3 pistas; D lista 4 (una no disponible) aunque la meta diga 10 → UI-Q3 | Álbum, pistas, estados | Catálogo | missing backend contract | M:L1163-1169; D:L1067-1073 |
| CAP-055 | M+D | artist | Hero circular, "1.4M monthly listeners" (D: "· 4 albums"), top tracks, Albums, Similar artists | Tocar álbum / similar | O: álbum → `album`; similar → `artist`. Fuente de los metadatos **pendiente de cruce** → UI-Q3, UI-Q40 | Oyentes, similares, años | Proveedor de metadatos | ambiguous | M:L365-392, L1170-1178; D:L513-540, L1074-1082 |
| CAP-056 | M+D | playlist | Hero ("joel · 6 songs · 38 min"), stats (4 on your server · 1 downloading · 1 queued), nota de prioridad | — | O: la playlist mezcla pistas disponibles y no disponibles | Playlist + estados | Playlists privadas | missing backend contract | M:L346-357, L1179-1186; D:L445-456, L1083-1090 |
| CAP-057 | M+D | detalle | Play / Shuffle | Tocar | O: Play reproduce la primera pista. Shuffle: en M solo activa el modo; en D (álbum) activa el modo y reproduce otra pista | Pistas del contexto | — | clear | M:L340-341, L1168; D:L436-437, L1072, L1081 |
| CAP-058 | M+D | detalle | "Download all" (M icono ⤓; D con texto) | Tocar | O: abre el selector de "thunder" (atajo del prototipo). ?: descarga en lote → UI-Q39, UI-Q41 | Pistas no disponibles | Adquisición en lote | ambiguous | M:L342, L1168; D:L438, L1072 |
| CAP-059 | M+D | playlist | "Tracks download in the order you see them. Drag to reprioritise" (D: "…the server queue") | Arrastrar | O: solo texto; las filas del detalle no tienen asa de arrastre → UI-Q50 | Prioridad | Prioridad de jobs | ambiguous | M:L931; D:L886 |
| CAP-060 | D | detalle | Cabecera de tabla #/Title/Album/State/Time | — | O: las columnas no se pueden ordenar | — | — | clear | D:L459-461 |

## H. Biblioteca

| ID | Plat. | Pantalla/ruta | Componente/control | Acción | Resultado esperado | Datos necesarios | Backend futuro | Estado | Evidencia |
|---|---|---|---|---|---|---|---|---|---|
| CAP-061 | M+D | library | M: filas (Liked songs, History "Last 30 days", Your playlists "3", Albums "186", Artists "92") + "Only yours". D: pestañas Albums/Artists/Liked songs/History | Tocar | O: en M cada fila abre **un único** elemento de ejemplo; en D las pestañas cambian entre grid y lista → UI-Q2, UI-Q14 | Colecciones | Biblioteca | ambiguous | M:L396-413, L1457-1463; D:L545-555, L1092, L1178-1182 |
| CAP-062 | M+D | favorites M / pestaña liked D | Liked songs + estado vacío ("No liked songs yet", CTA "Discover music" → home) | — | O: lista | Likes | Likes | missing backend contract | M:L429-458, L933, L1189-1193; D:L1096-1097 |
| CAP-063 | M+D | history M / pestaña history D | Historial agrupado: Today, Yesterday, Earlier this week | — | O: lista | Historial | Historial | missing backend contract | M:L1194-1201; D:L1098-1102 |
| CAP-064 | M+D | library | Albums | Tocar | O: M abre un álbum; D grid de 6 → `album`. ?: ¿guardados o catálogo? → UI-Q2 | Álbumes | — | ambiguous | M:L1461; D:L1095 |
| CAP-065 | M+D | library | Artists | Tocar | O: M abre un artista; D grid circular de 5 → `artist` | Artistas | — | ambiguous | M:L1462; D:L1093-1094 |
| CAP-066 | M | library | "Recently added" (grid 2×2) | Tocar | O: abre `album`. ?: ¿añadido por quién? → UI-Q60 | Fecha de alta | — | ambiguous | M:L414-425, L1464 |
| CAP-067 | — | — | Índice de playlists, álbumes o artistas como pantalla | — | No detectado como pantalla: en M la fila "Your playlists" abre una sola playlist; D no tiene pestaña Playlists → UI-Q14, UI-Q20 | — | — | unsupported/unknown | M:L1460; D:L1092, L1143 |
| CAP-068 | M+D | home, library, favorites, sheet | "Only yours", "Only you can see this", "Your playlists are private…" | — | O: texto de privacidad | — | Aislamiento por usuario | clear | M:L160, L400, L930, L1356; D:L137, L549 |

## I. Playlists

| ID | Plat. | Pantalla/ruta | Componente/control | Acción | Resultado esperado | Datos necesarios | Backend futuro | Estado | Evidencia |
|---|---|---|---|---|---|---|---|---|---|
| CAP-069 | D | sidebar | "+" New playlist | Clic | O: toast "Playlist created on your server"; no pide nombre → UI-Q5 | Nombre | Crear playlist | ambiguous | D:L85, L1155 |
| CAP-070 | M | reproductor → sheet | "Add to playlist" | Elegir | O: toast "Added to X"; no ofrece "Nueva playlist" → UI-Q5, UI-Q6 | Playlists | Añadir pista | missing backend contract | M:L756, L1354-1362, L1421, L1434 |
| CAP-071 | — | — | Renombrar, borrar, reordenar, quitar pista, portada | — | No detectado → UI-Q5 | — | — | unsupported/unknown | — |
| CAP-072 | M | sheet | Playlists privadas | — | O: "Nobody else on the server sees them" → UI-Q59 | — | — | clear | M:L1356 |

## J. Reproductor y cola

| ID | Plat. | Pantalla/ruta | Componente/control | Acción | Resultado esperado | Datos necesarios | Backend futuro | Estado | Evidencia |
|---|---|---|---|---|---|---|---|---|---|
| CAP-073 | M | global | Mini-player | Tocar | O: abre el reproductor completo | Pista actual | — | clear | M:L692-705, L1404 |
| CAP-074 | M | overlay | Reproductor completo | ⌄ / ≡ / botones | O: ⌄ cierra; ≡ y "Queue" abren la cola; "Add to playlist" abre el sheet | Pista actual | — | clear | M:L723-760, L1412-1413 |
| CAP-075 | D | global | Barra inferior persistente | — | O: siempre visible | — | — | clear | D:L763-800 |
| CAP-076 | M+D | reproductor | Play/Pause | Tocar | O: alterna | — | Streaming | clear | M:L701, L751, L1422; D:L777, L1210 |
| CAP-077 | M+D | reproductor | Anterior / Siguiente | Tocar | O: en M ambos reinician la pista; en D "Siguiente" pasa a la primera de la cola y "Anterior" reinicia. I: avanzar o retroceder en la cola | Cola | — | ambiguous | M:L750-752, L1429; D:L776-778, L1211-1212 |
| CAP-078 | M+D | reproductor | Shuffle | Tocar | O: activa o desactiva (cambia el color) | — | — | clear | M:L749, L1430; D:L775, L1213 |
| CAP-079 | M+D | reproductor | Repeat | Tocar | O: toggle de dos estados; no hay "repetir una" → UI-Q11 | — | — | ambiguous | M:L753, L1430; D:L779, L1213 |
| CAP-080 | M+D | reproductor | Barra de progreso / seek | Clic / arrastrar | O: en D un clic salta al 35 %; en M la barra tiene thumb pero no handler. I: seek por arrastre | Duración | Streaming por rangos | clear | M:L742-746; D:L781-787, L1217 |
| CAP-081 | D | barra | Mute + volumen | Clic | O: mute alterna; clic en la barra sube un 20 % | — | — | clear | D:L793-797, L1218-1220 |
| CAP-082 | D | barra | Badge "FLAC 24/96" / "320 kbps" | — | O: depende del ajuste hifi. **Pendiente de cruce con Downtify** → UI-Q52 | Formato del asset | Metadatos técnicos | ambiguous | D:L791, L1120 |
| CAP-083 | M+D | cola | Now playing + "Next up (n · contexto)" | — | O: en M es un overlay; en D es una pestaña del panel | Cola | ¿Cola sincronizada? | clear | M:L762-825; D:L700-757 |
| CAP-084 | M+D | cola | ✕ quitar | Tocar | O: elimina la pista de la cola | — | — | clear | M:L807, L1416; D:L743, L1205 |
| CAP-085 | M+D | cola | "Clear" | Tocar | O: vacía la cola + toast | — | — | clear | M:L767, L1419; D:L719, L1208 |
| CAP-086 | M+D | cola | Asa de arrastre (tres barras, cursor grab) | Arrastrar | O: visual, sin handler. I: reordenar | — | — | clear | M:L799-803; D:L730-734 |
| CAP-087 | M+D | cola | "Playing from Rock Classics" + "Open" | Tocar | O: abre `playlist` | Contexto | — | clear | M:L812-822; D:L748-755 |
| CAP-088 | M+D | cola vacía | "Melora will keep playing from Rock Classics when this track ends" | — | O: texto. ?: autoplay o radio cuando se acaba el contexto → UI-Q11 | Contexto | — | ambiguous | M:L791-796, L921; D:L721-726, L878 |
| CAP-089 | D | panel Now playing | Ficha: Format, File size, Added, Your plays | — | O: valores simulados → UI-Q60 | Metadatos técnicos + escuchas por usuario | — | missing backend contract | D:L688-695, L1197-1202 |
| CAP-090 | D | panel Now playing | "Go to artist" | Clic | O: abre `artist` | — | — | clear | D:L696, L1142 |
| CAP-091 | — | — | Añadir a la cola / reproducir a continuación | — | No detectado → UI-Q6 | — | — | unsupported/unknown | — |
| CAP-092 | D | panel Queue | Clic en una fila de la cola | Clic | O: reproduce esa pista | — | — | clear | D:L735, L1205 |

## K. Perfil y ajustes

| ID | Plat. | Pantalla/ruta | Componente/control | Acción | Resultado esperado | Datos necesarios | Backend futuro | Estado | Evidencia |
|---|---|---|---|---|---|---|---|---|---|
| CAP-093 | M | profile | Cabecera ("Listener since 2023 · 12,480 tracks") + 10 filas | Tocar | O: navega a sub, lastfm, settings o server → UI-Q19 | Perfil | Perfil | missing backend contract | M:L460-520, L929, L1474-1485 |
| CAP-094 | M | sub editProfile | Avatar ("Change", "PNG or JPG, up to 2 MB"), Display name, About you, "Visible to other accounts" | Tocar / toggle | O: toasts y toggle local → UI-Q59 | Perfil, avatar | Subida de avatar | ambiguous | M:L537-546, L960, L1210-1217 |
| CAP-095 | M | sub account | Change password, Two-factor ("Off"), Active sessions (dispositivo, ciudad, cuándo, "Current"), "Sign out everywhere" | Tocar | O: toasts → UI-Q35, UI-Q36, UI-Q37 | Sesiones por dispositivo | Gestión de sesiones | missing backend contract | M:L1218-1229 |
| CAP-096 | M | sub appearance | Theme ("Dark"), Artwork density, Language, Reduced motion | Tocar | O: solo cambian el idioma y "Reduced motion" → UI-Q12 | Preferencias | Preferencias | ambiguous | M:L1230-1238 |
| CAP-097 | M | sub notifs | Download finished, New release from artists you follow, Server problems | Toggle | O: toggles locales → UI-Q28, UI-Q7 | Preferencias | Notificaciones | ambiguous | M:L1239-1246 |
| CAP-098 | M | sub privacy | Share what I play, Keep listening history, Use my history for recommendations, "Clear my history" | Toggle / acción | O: toggles locales; "Clear" muestra un toast → UI-Q59, UI-Q61 | Preferencias, historial | Privacidad | ambiguous | M:L1247-1255 |
| CAP-099 | M | sub device | "Cache on this phone 1.4 GB", "Offline copies 38", "Keep offline copies — Keep liked songs on the phone", Streaming quality, Clear cache | Toggle / tocar | O: toggle local. **Contradice CAP-053** → UI-Q48 | Caché local | — | ambiguous | M:L1256-1264 |
| CAP-100 | M | sub help | Version 1.6.2, Guides, Send diagnostics, Open source licenses | Tocar | O: toasts → UI-Q62 | — | ¿Diagnóstico? | ambiguous | M:L1265-1268 |
| CAP-101 | M+D | settings | Playback: Highest quality ("FLAC when available"), Gapless, Equalizer ("Flat") | Toggle | O: toggles; el ecualizador no hace nada → UI-Q12, UI-Q54 | Preferencias | Streaming / transcodificación | ambiguous | M:L1487; D:L1185 |
| CAP-102 | M+D | settings | Downloads: Auto-download liked songs ("Saved to your server"), Download quality "FLAC / 320", Simultaneous downloads "2" | Toggle | O: toggle; valores fijos → UI-Q51, UI-Q53 | Preferencias | Cola / adquisición | ambiguous | M:L1488; D:L1186 |
| CAP-103 | D | settings | Desktop: Download notifications, "Mini player window — Small always-on-top window", Keyboard shortcuts ("Space · ⌘K · ⌘⇧D") | Toggle / tocar | O: toggles; los atajos solo muestran un toast → UI-Q22, UI-Q23 | Preferencias | — | ambiguous | D:L1187 |
| CAP-104 | D | settings | Server: "Connected server — music.melora.io · v1.6" (Change), Last.fm (Connect), Language | Tocar | O: toasts; el idioma cambia → UI-Q18, UI-Q19 | — | — | ambiguous | D:L1188 |
| CAP-105 | D | settings | Tarjeta de perfil (joel, "Listener since 2023 · music.melora.io", stats del servidor) | — | O: estática | Perfil + stats | — | missing backend contract | D:L617-631, L876 |

## L. Last.fm

| ID | Plat. | Pantalla/ruta | Componente/control | Acción | Resultado esperado | Datos necesarios | Backend futuro | Estado | Evidencia |
|---|---|---|---|---|---|---|---|---|---|
| CAP-106 | M+D | lastfm M / settings D | Connect / Disconnect Last.fm | Tocar | O: en M cambia al instante ("Connected as joel_rocks"), muestra un toast y desbloquea recomendaciones; en D solo un toast "Last.fm connected". **No aparece ningún paso de autorización externa.** El protocolo está pendiente de verificación; no se asume OAuth 2.0 → UI-Q43 | Vínculo, usuario de Last.fm | Vinculación | ambiguous | M:L655-672, L1492-1505; D:L1188 |
| CAP-107 | M+D | lastfm / settings | "Automatic scrobbling", "Melora sends every play to your profile" | — | O: texto → UI-Q44 | Eventos de reproducción | Scrobbling | missing backend contract | M:L1495-1497; D:L1188 |
| CAP-108 | M | lastfm | "Recently scrobbled" | — | O: visible si hay conexión → UI-Q46 | Scrobbles | ¿API de Last.fm o historial local? | ambiguous | M:L673-680, L1503 |
| CAP-109 | M | lastfm | Ventajas "Your loved tracks in sync" y "Recommendations on Home" | — | O: texto → UI-Q45, UI-Q9 | Loved tracks | Sincronizar likes ↔ loved | ambiguous | M:L1496-1500 |
| CAP-110 | M | profile | Fila Last.fm (Connected / Not connected) | Tocar | O: abre `lastfm` | Estado del vínculo | — | clear | M:L1481 |

## M. Administración (solo móvil)

| ID | Plat. | Pantalla/ruta | Componente/control | Acción | Resultado esperado | Datos necesarios | Backend futuro | Estado | Evidencia |
|---|---|---|---|---|---|---|---|---|---|
| CAP-111 | M | profile | Bloque "Server administration" (badge Admin); visible si la prop `isAdmin` es true (valor por defecto) | Tocar filas | O: abre las subvistas de administración → UI-Q16, UI-Q31 | Rol | RBAC | ambiguous | M:L485-507, L879, L961, L1466-1473 |
| CAP-112 | M | sub admUsers | Lista de usuarios con rol (Owner, Admin, Listener, Invited) y email; stats "4 accounts · 1 invited"; "Invite a user" | Tocar | O: toasts → UI-Q30, UI-Q31 | Cuentas, roles, invitaciones | Usuarios / invitaciones | missing backend contract | M:L953, L1269-1279 |
| CAP-113 | M | sub admQueue | "Jobs by account" (usuario, nº de jobs, active/queued); "Pause the whole queue — Affects every account"; "Maximum parallel jobs 2"; "Retry failed jobs" | Toggle / tocar | O: agrupación por usuario en vivo → UI-Q58, UI-Q50 | Jobs con propietario | Cola global | ambiguous | M:L1280-1304 |
| CAP-114 | M | sub admLibrary | 12,480 tracks, último escaneo hace 2 h, Music folder "/srv/music", escaneo automático cada 6 h, "Watch for file changes", "Store a transcoded copy — MP3 320", "Scan now" | Toggle / tocar | O: toggles y toasts → UI-Q10, UI-Q54 | Configuración | Escaneo de carpeta, transcodificación | ambiguous | M:L1305-1315 |
| CAP-115 | M | sub admStorage | Barra de disco 1.2/2 TB (Music, Artwork, Backups), "Nightly backup — 03:00, external disk", última copia, "Back up now" | Toggle / tocar | O: toggles y toasts → UI-Q66 | Uso de disco | Backups | ambiguous | M:L1316-1328 |
| CAP-116 | M | sub admSources | Orden de prioridad ("Primary provider" FLAC y 320, "Secondary provider" 320, "Archive mirror" apagado), "Minimum quality 320 kbps", "Add source" | Tocar | O: toasts. **Pendiente de cruce con Downtify** → UI-Q42 | Proveedores | Adaptadores | ambiguous | M:L1329-1340 |

## N. No detectados o transversales

| ID | Plat. | Pantalla/ruta | Componente/control | Acción | Resultado esperado | Datos necesarios | Backend futuro | Estado | Evidencia |
|---|---|---|---|---|---|---|---|---|---|
| CAP-117 | — | — | Importar playlist de Spotify por URL | — | **No detectado** en ninguno de los dos prototipos, aunque es un requisito confirmado en `product.md`. **Pendiente de cruce con Downtify** → UI-Q38, UI-Q39 | — | Importación | unsupported/unknown | Búsqueda de "spotify" sin coincidencias en los tres `.dc.html` |
| CAP-118 | — | — | Seguir artista | — | **No detectado**. Solo aparece en el texto de una notificación: "New release from artists you follow" → UI-Q7 | — | Follows | unsupported/unknown | M:L944, L1243 |
| CAP-119 | — | — | Menú contextual / pulsación larga / clic derecho | — | **No detectado** → UI-Q6 | — | — | unsupported/unknown | Búsqueda de "context" sin coincidencias |
| CAP-120 | — | — | Ordenar o filtrar la biblioteca y las listas | — | **No detectado** (solo existen los chips de búsqueda, CAP-032, y las pestañas de biblioteca, CAP-061) | — | — | unsupported/unknown | Búsqueda de "sort" sin coincidencias |
| CAP-121 | — | — | Registro de cuenta / recuperar contraseña | — | **No detectado** → UI-Q30, UI-Q37 | — | — | unsupported/unknown | Búsqueda de "register/forgot/sign up" sin coincidencias |
| CAP-122 | — | — | Borrar una pista o asset del servidor, o quitarla de la biblioteca | — | **No detectado** → UI-Q56 | — | — | unsupported/unknown | — |
| CAP-123 | M+D | todas | Carátulas | — | O: en el prototipo siempre degradado + iniciales, **placeholder de la herramienta**; admStorage menciona "Artwork 24 GB". **Decidido (D-41):** artwork real servido por MeloraServer en canciones, álbumes, artistas, playlists, mixes, búsqueda, recomendaciones, cola, historial, biblioteca y reproductor; deduplicado por recurso `Artwork`; independiente de que el audio esté descargado; mosaico determinista para playlists y mixes sin portada propia; iniciales solo como fallback | Artwork | Metadatos / imágenes / mosaicos | clear | M:L880-889, L1320; D:L838-847 |

---

## Cobertura del checklist (sección 3, "Examples of things to detect")

| Ejemplo | Resultado | CAP |
|---|---|---|
| Home feed | Detectado (las secciones difieren entre M y D) | CAP-023…030 |
| Search | Detectado (local + externo; los filtros son ambiguos) | CAP-031…037 |
| Artist pages | Detectado (sin botón de seguir) | CAP-055 |
| Album pages | Detectado | CAP-054 |
| Playlist pages | Detectado (con stats de descarga) | CAP-056, CAP-059 |
| Liked songs | Detectado | CAP-044, CAP-062 |
| Player/queue | Detectado | CAP-073…092 |
| Profile/settings | Detectado: M completo; D solo Settings | CAP-093…105 |
| Last.fm linking | Detectado, **sin flujo de autorización** | CAP-106…110 |
| Spotify import | **No detectado** | CAP-117 |
| Download indicators | Detectado (filas, badge, píldora, pantalla) | CAP-011, 015, 038, 046…053 |
| Desktop sidebars/mini-player | Sidebar izquierdo y panel derecho detectados; barra de reproducción persistente; la "Mini player window" solo existe como ajuste, sin diseño de la ventana | CAP-012, 017, 018, 021, 075, 103 |
| Mobile bottom navigation | Detectado | CAP-011 |
| Context menus | **No detectado** | CAP-119 |
| Sorting/filtering | Parcial: chips de búsqueda y pestañas; **ordenación no detectada** | CAP-032, 061, 120 |
| Create/edit playlist | Parcial: crear solo en D (toast); añadir solo en M; editar **no detectado** | CAP-069…072 |
| Follow artist | **No detectado** (solo el texto de una notificación) | CAP-118 |
| Recommendations/mixes | Detectado (fuente ambigua) | CAP-025, 027, 109 |

## Pendiente de cruce con Downtify (no asumir)

CAP-036 (búsqueda externa), CAP-039 (descarga y deduplicación), CAP-040 (matching y confianza), CAP-041 (reintentos), CAP-046/048/050/051 (modelo de cola, concurrencia y métricas), CAP-055 (metadatos de artista), CAP-058 (lote), CAP-082 y CAP-101/102 (calidades reales), CAP-113/114/116 (cola global, carpeta, fuentes), CAP-117 (importación de Spotify), CAP-123 (artwork).
