# Diferencias móvil / desktop — shell, layout e interacción

Fecha: 2026-09-11. Este documento es narrativo; el detalle de cada capacidad está en `client-capability-matrix.md` y `feature-matrix.md` (se cita el CAP-###, sin repetir filas).
Leyenda: **O** = observado · **I** = inferido · **?** = desconocido.

## 1. Principio

O: los dos prototipos comparten tokens visuales, datos simulados, textos (EN/ES) y el modelo de estados de pista. Su estructura, en cambio, es claramente distinta. Encaja con `client-phase-1.md` ("Distinct mobile and desktop shells"). El desktop **no** es una versión ampliada del móvil. Ninguno de los dos se adapta de forma responsive: el móvil está pensado para un marco de 393 px y el desktop para un stage de 1440 px que se escala (D:L931-937).

## 2. Shell

| Aspecto | Móvil (O) | Desktop (O) |
|---|---|---|
| Regiones persistentes | Contenido con scroll, mini-player flotante y bottom nav (CAP-011, CAP-073) | Barra de título, sidebar izquierdo de 250 px, área principal, panel derecho opcional de 312 px y barra de reproducción inferior (CAP-012…015, CAP-021, CAP-075) |
| Navegación primaria | 5 pestañas: Home, Search, Library, Downloads, Profile | 6 entradas: Home, Search, Downloads, Your library, Playlist, Settings. Además, la lista de playlists con "+" (CAP-017, CAP-069) |
| Acceso a la cuenta | Pestaña Profile, que agrupa perfil, ajustes, Last.fm, servidor y administración | El avatar lleva a Settings; no hay perfil (CAP-016, CAP-105) |
| Búsqueda | Una pestaña más | Campo global en la barra de título, con ⌘K (CAP-014) |
| Descargas | Pestaña con badge | Entrada en el sidebar con contador + píldora en la barra de título (CAP-015) |
| Estado del servidor | Tarjeta dentro del perfil | Tarjeta fija al pie del sidebar (CAP-018) |
| Cromo de ventana | Marco de dispositivo simulado (solo del prototipo) | Semáforos de macOS y botones ‹ › dentro de la app (? → UI-Q22) |

## 3. Navegación y flujo

- **Onboarding:** el móvil tiene el flujo completo splash → server → login → home (CAP-001…007). El desktop arranca directamente en home con una pista sonando (CAP-010). → UI-Q18.
- **Profundidad:** en el móvil, los detalles, listas y subvistas se abren a pantalla completa y tienen su propio botón ‹. En el desktop todo se carga en el área central y las regiones laterales se mantienen.
- **Atrás:** en ambos, "atrás" lleva siempre a Home. En el móvil, las subvistas de perfil vuelven al perfil. En el desktop, "Adelante" no hace nada (CAP-013). I: se espera una pila de navegación real. → UI-Q13.
- **Biblioteca:** en el móvil es un hub de filas que llevan a un **único** elemento de ejemplo, más un grid de "Recently added". En el desktop son pestañas (Albums/Artists en grid, Liked/History en lista). Favoritos e historial son pantallas en el móvil y pestañas en el desktop (CAP-061…066). → UI-Q2, UI-Q14.
- **Playlists:** en el desktop tienen presencia fija en el sidebar y un "+" para crear. En el móvil solo aparecen en un carrusel de Home y en la biblioteca. Ninguno de los dos tiene un índice de playlists (CAP-067). → UI-Q20.

## 4. Reproducción

- **Móvil:** la reproducción está en tres niveles. El mini-player flotante (encima de la nav) abre el reproductor completo, y desde ahí se llega a la cola, también a pantalla completa. "Add to playlist" solo existe en el reproductor (CAP-070, CAP-073, CAP-074, CAP-083).
- **Desktop:** los controles están siempre visibles en la barra inferior, que además incluye el volumen, un seek por clic y un badge de calidad (CAP-080…082). El panel derecho alterna entre "Now playing" (con ficha técnica y "Go to artist", CAP-089, CAP-090) y "Queue". Cuando el panel se cierra, solo el botón ≡ de la barra lo vuelve a abrir, y lo hace en Queue (CAP-021). → UI-Q25.
- **Comportamiento distinto en el prototipo:** "Siguiente" avanza en la cola solo en el desktop (CAP-077). Shuffle en un álbum empieza a reproducir solo en el desktop (CAP-057). El like en las filas solo existe en el desktop (CAP-044).

## 5. Listas de pistas

- **Móvil:** usa el componente compartido `TrackRow` (portada de 48 px, título, artista + etiqueta de estado, barra de progreso con MB, MB/s y ETA, valor a la derecha y un botón de acción).
- **Desktop:** reimplementa la fila como una **tabla** con columnas (#, Title, Album, State, Time y acción o ♥). En la pantalla de descargas añade ✕ para cancelar (CAP-042, CAP-060).
- I: conviene un modelo de fila compartido con dos presentaciones: compacta en móvil y tabular en desktop.

## 6. Diálogos y feedback

- **Selección de versión:** bottom sheet en el móvil, que se cierra al tocar fuera. Modal centrado con "Cancel" en el desktop (CAP-040).
- **Toast:** en el móvil aparece encima del mini-player y la nav; en el desktop, centrado abajo, encima de la barra (CAP-019).

## 7. Controles exclusivos

**Solo en móvil (O):** splash, conexión al servidor, QR y login (CAP-001…007); pestaña Profile y sus 7 subvistas (CAP-093…100); pantalla de Last.fm con "Recently scrobbled" (CAP-106…110); administración del servidor (CAP-111…116); "Because you played" y el carrusel de playlists en Home (CAP-027, CAP-028); Recently added (CAP-066); sheet "Add to playlist" (CAP-070).

**Solo en desktop (O):** ‹ › y ⌘K (CAP-013, CAP-014); píldora de descargas (CAP-015); playlists en el sidebar y "+ New playlist" (CAP-017, CAP-069); "Resume listening" y accesos rápidos (CAP-029, CAP-030); "Pause all", "Clear finished", stats de descargas y cancelar (CAP-042, CAP-048…050); cabecera de tabla (CAP-060); panel derecho con ficha técnica y "Go to artist" (CAP-021, CAP-089, CAP-090); volumen, seek por clic y badge de calidad (CAP-080…082); ajustes Desktop: ventana mini-player siempre visible y atajos "Space · ⌘K · ⌘⇧D" (CAP-103); selector de idioma en la barra de título (CAP-020).

## 8. Gestos y entrada

- **Móvil (O):** solo hay taps. El tirador del sheet (M:L830) y las asas de la cola (CAP-086) son visuales y no tienen lógica. No hay swipe para cerrar el reproductor, ni swipe en el mini-player, ni pulsación larga (CAP-119). → UI-Q15.
- **Desktop (O):** estados hover (`style-hover`) en casi todos los elementos interactivos; seek y volumen por clic; atajos de teclado anunciados pero sin mapa completo. No hay menú con clic derecho (CAP-119). Las asas de la cola no tienen lógica. → UI-Q22.
- I: en ambas plataformas se espera arrastrar para reordenar la cola, y en el desktop, soporte de teclado.

## 9. Diferencias de texto

- "Saved to your server, not your phone" (M:L925) frente a "…not this computer" (D:L869).
- `notOnServerSub` en el desktop añade "— every device gets it" (D:L868).
- UNAVAILABLE se llama "Not on your server" en el móvil (M:L913) y "Not on server" en el desktop (D:L880).
- `profileMeta` es "Listener since 2023 · 12,480 tracks" en el móvil (M:L929) y "Listener since 2023 · music.melora.io" en el desktop (D:L876).
- El degradado primario del móvil empieza en `#2E7BFF` y el del desktop en `#00C2FF` (ver `ui-map.md` §4).

I: son diferencias de redacción o de acabado visual. No bloquean nada, pero habría que unificarlas en un único catálogo de textos.

## 10. Implicaciones para Flutter (inferidas; no son una decisión)

- La elección de shell (móvil o desktop) debería hacerse en un solo sitio, con un criterio decidido (plataforma, ancho, o ambos). → UI-Q21.
- Conviene que las rutas y los modelos de vista sean comunes y que cada shell tenga su propia composición. Hay pantallas que solo existen en una plataforma (administración y Last.fm en móvil; panel derecho en desktop) hasta que se resuelvan UI-Q16, UI-Q18 y UI-Q19.
