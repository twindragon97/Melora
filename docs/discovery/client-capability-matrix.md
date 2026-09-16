# Client capability matrix — paridad móvil / desktop (sección 4)

Fecha: 2026-09-11. Las filas remiten a los IDs de `feature-matrix.md` (CAP-###) y a las preguntas de `open-questions.md` (UI-Q#).
Que los layouts sean distintos es lo esperado. Esta matriz compara **capacidades y comportamiento**, no si un shell es clon del otro.
En "Same behavior?" se usa: **Sí** · **No** · **Parcial** · **n/a** (solo existe en una plataforma).

| Capability | Mobile | Desktop | Same behavior? | Visual divergence | Clarification needed |
|---|---|---|---|---|---|
| Splash (CAP-001) | Sí, pasa a server a los 2,2 s | No existe | n/a | — | UI-Q18 |
| Conexión al servidor + estados + QR (CAP-002…004) | Sí | No existe | n/a | — | UI-Q18, UI-Q26, UI-Q34 |
| Login + recordar dispositivo (CAP-005…007) | Sí | No existe | n/a | — | UI-Q18, UI-Q33 |
| Cambiar servidor (CAP-008) | Pantalla `server` | Fila en Settings (toast) | No (prototipo) | Pantalla completa vs fila | UI-Q18 |
| Sign out (CAP-009) | Vuelve a login | Toast | No (prototipo). I: igual en producción | Botón a ancho completo vs alineado a la izquierda | — |
| Navegación primaria (CAP-011, CAP-012) | Bottom nav: Home, Search, Library, Downloads, Profile | Sidebar: Home, Search, Downloads, Library, Playlist, Settings | Parcial: destinos distintos (Profile vs Settings/Playlist) | Tabs inferiores vs lista lateral | UI-Q19, UI-Q20 |
| Atrás / historial (CAP-013) | Botón ‹ en cada pantalla; siempre a Home | ‹ › en la barra de título; Atrás a Home, Adelante no hace nada | No | — | UI-Q13 |
| Búsqueda (CAP-014, CAP-031, CAP-037) | Pestaña Search | Campo en la barra de título + ⌘K | Sí (resultado) | Campo en la pantalla vs en el cromo global | — |
| Filtros de búsqueda (CAP-032) | No hacen nada | Muestran resultados | No (prototipo). I: filtrar por tipo | — | — |
| Recientes y Browse (CAP-033, CAP-034) | Sí | Sí | Sí | 1 columna vs 2 columnas | UI-Q8 |
| Resultados locales / externos (CAP-035, CAP-036) | TrackRow | Tabla con columnas Album y State | Sí | Densidad | UI-Q40 |
| Secciones de Home (CAP-023…030) | Recently played, 2 mixes, 4 quick picks, "Because you played", Your playlists | Resume, 6 accesos rápidos, 4 mixes, 5 quick picks, Recently played | Parcial | Carruseles vs grids | UI-Q8, UI-Q9, UI-Q60 |
| Estados de pista (CAP-038) | Etiqueta en línea, barra, "#pos" en cola | Chip en la columna State, barra | Sí (mismos 5 estados) | Etiqueta vs chip | UI-Q41 |
| Descargar + selector de versión (CAP-039, CAP-040) | Bottom sheet | Modal centrado con "Cancel" | Sí | Sheet vs modal | UI-Q41, UI-Q49 |
| Tocar una pista no disponible (CAP-043) | Toast con el estado | Empieza la descarga | **No** | — | UI-Q4 |
| Retry (CAP-041) | Sí | Sí | Sí | — | — |
| Cancelar descarga (CAP-042) | No | Sí | No | — | UI-Q50 |
| Like (CAP-044) | Mini-player y reproductor; punto en filas | Filas, barra y panel | Parcial | Punto vs botón ♥ | UI-Q6 |
| Pantalla Descargas (CAP-046, CAP-047, CAP-053) | Grupos + estado vacío + nota | Igual, con stats y acciones globales | Parcial | — | UI-Q48, UI-Q49 |
| Pause/Resume all, Clear finished (CAP-048, CAP-049) | No | Sí | n/a | — | UI-Q50, UI-Q55 |
| Métricas de descarga (CAP-050, CAP-051) | MB/s y ETA por fila | Stats agregadas + % por fila | Parcial | — | UI-Q27 |
| Indicador de descargas en la navegación (CAP-011, CAP-015) | Badge en la pestaña | Contador en el sidebar + píldora en la barra | Sí | — | — |
| Álbum (CAP-054) | 3 pistas | 4 pistas (incluye una no disponible) | Sí (plantilla) | Lista vs tabla | UI-Q3 |
| Artista (CAP-055) | Sí | Sí (+ nº de álbumes) | Sí | Carrusel vs grid | UI-Q3, UI-Q40 |
| Detalle de playlist + stats + prioridad (CAP-056, CAP-059) | Sí | Sí ("…the server queue") | Sí | — | UI-Q50 |
| Play / Shuffle / Download all (CAP-057, CAP-058) | Iconos | Botones con texto; Shuffle también reproduce | Parcial | Icono vs texto | UI-Q39, UI-Q41 |
| Biblioteca (CAP-061, CAP-064…066) | Hub de filas + Recently added | Pestañas con grid o lista | **No** (estructura) | — | UI-Q2, UI-Q14 |
| Liked songs / History (CAP-062, CAP-063) | Pantallas propias | Pestañas de la biblioteca | Sí (datos) | — | — |
| Índice de playlists (CAP-067) | No (fila → una playlist) | No (lista en el sidebar) | — | — | UI-Q14, UI-Q20 |
| Crear playlist (CAP-069) | No | "+" (toast, sin nombre) | No | — | UI-Q5 |
| Añadir a playlist (CAP-070) | Sheet desde el reproductor | No | No | — | UI-Q5, UI-Q6 |
| Editar playlist (CAP-071) | No | No | — | — | UI-Q5 |
| Superficie de reproducción (CAP-073…075) | Mini-player + reproductor completo | Barra inferior + panel derecho | Sí (controles) | Overlay vs regiones persistentes | — |
| Siguiente / Anterior (CAP-077) | Reinicia la pista | Avanza en la cola | No (prototipo). I: avanzar en la cola | — | — |
| Repeat (CAP-079) | De dos estados | De dos estados | Sí | — | UI-Q11 |
| Seek (CAP-080) | Visual (thumb) | Clic | Sí (I) | — | — |
| Volumen / mute (CAP-081) | No (I: el del sistema) | Sí | n/a | — | — |
| Badge de calidad (CAP-082) | No | Sí | n/a | — | UI-Q52 |
| Cola (CAP-083…088, CAP-092) | Overlay de pantalla completa | Pestaña del panel; clic en una fila reproduce | Parcial | — | UI-Q11 |
| Ficha de la pista + "Go to artist" (CAP-089, CAP-090) | No | Sí | n/a | — | UI-Q60 |
| Perfil (CAP-093, CAP-105) | Pantalla completa | Tarjeta dentro de Settings | Parcial | — | UI-Q19 |
| Editar perfil, cuenta y seguridad, apariencia, notificaciones, privacidad, dispositivo, ayuda (CAP-094…100) | Sí | **No** | n/a | — | UI-Q19 |
| Ajustes de reproducción y descargas (CAP-101, CAP-102) | Sí | Sí | Sí | — | UI-Q51, UI-Q53, UI-Q54 |
| Ajustes de escritorio (CAP-103) | n/a | Sí | n/a | — | UI-Q22, UI-Q23 |
| Last.fm (CAP-106…110) | Pantalla dedicada + scrobbles + estado en el perfil | Solo una fila en Settings | **No** | — | UI-Q19, UI-Q43 |
| Administración del servidor (CAP-111…116) | Sí (según rol) | **No** | n/a | — | UI-Q16 |
| Idioma (CAP-020) | En Appearance / Settings | En la barra de título y en Settings | Sí | — | UI-Q24 |
| Toast (CAP-019) | Sí | Sí | Sí | Encima de la nav vs centrado abajo | — |
| Panel lateral derecho (CAP-021) | n/a | Sí | n/a | — | UI-Q25 |
| Punto de corte entre shells / tablet | — | — | — | Desktop pensado a 1440 px y escalado | UI-Q21 |
| Iconos y artwork (CAP-123) | Glifos Unicode + degradados | Igual | Sí | — | UI-Q17, UI-Q57 |
| Importar de Spotify (CAP-117) | No detectado | No detectado | — | — | UI-Q38 |
| Seguir artista (CAP-118) | No detectado | No detectado | — | — | UI-Q7 |
| Menús contextuales / añadir a la cola (CAP-119, CAP-091) | No detectado | No detectado | — | — | UI-Q6 |
| Registro / recuperar contraseña (CAP-121) | No detectado | No detectado | — | — | UI-Q30, UI-Q37 |
| Borrar una pista del servidor (CAP-122) | No detectado | No detectado | — | — | UI-Q56 |
