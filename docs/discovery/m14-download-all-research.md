# M14 · «Download all» de una lista entera — investigación

Fecha de verificación: **2026-10-19**. Regla aplicada: `.claude/rules/look-at-spotify-first.md`.
Etiquetas: **[OF]** documentación oficial del fabricante · **[FS]** foros, prensa o terceros.
Sin código. Contexto previo que **no** se reabre: D-82 §6–§15, D-83, D-210 (`docs/roadmap.md`),
`docs/discovery/failed-track-playback-ux.md` (L6).

> Traducción obligatoria: en Spotify/YTM/Apple «descargar» es **copia offline en el
> dispositivo del usuario**. En Melora es **adquisición en el servidor** hacia una pool
> **compartida** (D-82 §3, D-83 §1). Lo que en ellos es estructural del dispositivo
> (límites por dispositivo, 30 días, Wi-Fi, almacenamiento) **no se traslada**.

## Hallazgo principal: tres modelos distintos

| Modelo | Quién | Unidad | Fuente |
|---|---|---|---|
| A. **Toggle persistente por lista** («esta lista se mantiene descargada») | Spotify, YouTube Music | la lista | YTM [OF], frase verificada en la página; Spotify en parte [OF], el auto-sync solo [FS] |
| B. **Ajuste global** «descarga todo lo que entre en mi biblioteca» | Apple Music *Automatic Downloads* (desactivado por defecto) | la biblioteca entera | [FS] (solo hay archivo de 2017 en support.apple.com) |
| C. **Flag de monitorización + búsqueda periódica + «buscar lo que falta» manual** | Lidarr | artista/álbum | [OF] wiki Servarr |

El modelo C es el más cercano a Melora (la adquisición la hace un servidor, no el dispositivo).

## 1. Dónde está el control y qué hace

**Hallazgos**
- Spotify [OF]: no se descargan canciones sueltas; se descarga la **playlist/álbum** con el icono de descarga (flecha) en su cabecera, en móvil y escritorio. Quitar: Your Library › Downloaded › abrir la lista › **flecha verde** › Remove; o «Remove all downloads» en Ajustes › Almacenamiento. [L1]
- Spotify, persistencia del toggle: la página oficial **no dice** si lo añadido después se descarga solo. [FS] un moderador de la comunidad afirma que con el toggle activo, lo que se añada a la playlist o a Liked se descarga automáticamente, y que quitar el like la saca de descargas; otros hilos dicen que hace falta abrir la app con conexión. Una playlist **nueva** no se descarga sola. [L2][L3][L4]
- YouTube Music [OF]: menú › Download, o flecha en la página de detalle. Literal: *«Downloaded playlists are refreshed daily in the background when the user is connected to Wi-Fi.»* (solo habla de playlists, no de álbumes). Además *Smart Downloads* descarga según el historial. Es la prueba oficial más fuerte del modelo A. [L5]
- Apple Music [FS]: Ajustes › Música › Descargas › *Automatic Downloads*: toda canción añadida a la biblioteca se descarga; desactivado por defecto. [L6]
- Lidarr [OF]: al añadir artista, opción *Monitor* (All / Future / **Missing** / Existing / First / Latest / None) que es **una vez**; aparte *Monitor New Items* (**All Albums / New Albums / None**) que es **continuo** en cada refresco de metadatos; casilla *Start Search for Missing Albums* que lanza búsqueda inmediata «en vez de esperar a la próxima programada». [L7]

**Estructura estable:** el control vive en la **cabecera de la lista**; el estado «on» es visible (flecha verde/rellena); apagarlo deshace. **Etiquetas exactas:** varían por versión, no se fijan.

**Recomendación Melora**
- Ubicación ya resuelta por los prototipos (CAP-057/058, UI-Q39/41): botón «Download all» de cabecera, hoy «Coming soon» (D-210). No se reabre.
- Lo abierto es **one-shot vs persistente** (pregunta P1). D-82 modela `Download all` como `BulkDownloadRequest` **one-shot**; un toggle persistente es un **concepto nuevo** (suscripción de lista, que se re-evalúa cuando la lista cambia) y necesitaría decisión del owner y probablemente un ADR, no es una ampliación pequeña.
- **«Apagar» no puede borrar audio**: la pool es compartida (D-82 §14). En Melora apagar solo puede significar «retirar mi interés / dejar de seguir la lista» y cancelar mis solicitudes pendientes. Diferencia **estructural**, no de etiqueta.

## 2. Progreso, orden y fallos

**Hallazgos**
- Spotify [OF]: cada canción/lista muestra si su descarga terminó o quedan pistas pendientes; icono de «tracks not downloaded»; en modo offline lo no descargado sale en gris. [L1]
- Spotify [FS]: estado «Waiting to download» que se atasca; causa frecuente, pistas en gris (retiradas o no disponibles en el país) dentro de la lista; listas grandes (610 pistas) atascadas semanas. [L8] Comportamiento al reproducir pistas en gris ya recogido en `failed-track-playback-ux.md` (L6).
- **Orden de descarga de Spotify: no documentado** [desconocido]; no se infiere.
- Pantalla global: Spotify tiene el filtro **Downloaded** en Your Library [OF] [L1]; no se encontró una cola global de descargas oficial.
- Lidarr [OF, vía extractos de buscador]: vista *Wanted › Missing* (y *Cutoff Unmet*) para buscar lo que falta; la sincronización RSS **solo mira hacia delante**, lo antiguo hay que buscarlo explícitamente (botón de búsqueda del álbum o Wanted). [L9][L10] Estado «parcialmente descargado» (algunas pistas sí, otras no) en el calendario [OF, vía extracto] [L10]. La página `library.md` no tiene «Search All»: su barra es *Update All/Filtered/Selected*, que **refresca metadatos**, no busca [OF] [L7].

**Recomendación Melora — ya cubierto por D-82, se mapea en vez de re-recomendar:**
- Estado por pista y resumen agregado en cabecera → **ya cubierto** D-82 §1, §5, §13.
- Orden = orden visible, reordenable → **ya cubierto** D-82 §8 (más determinista que Spotify).
- `failed` no se reintenta solo, «Try again» → **ya cubierto** D-82 §7; `needs_pick` no bloquea → §13.
- Pista no disponible en origen: mostrar en su estado y **no atascar el lote** (lo contrario es justo el fallo de Spotify [L8]) → ya cubierto por §13.
- Si se adopta el toggle persistente: tomar de Lidarr la distinción **refresco hacia delante (lo nuevo) vs backfill explícito (lo que falta)**, y no reintentar fallidas en cada refresco.

## 3. Límites, confirmación y red

**Hallazgos**
- Spotify [OF]: 10.000 pistas por dispositivo, 5 dispositivos, conectarse cada 30 días; descargas solo por Wi-Fi por defecto, ajuste «Downloads over cellular». [L1]
- YouTube Music [OF]: conectarse cada 30 días; limitar descargas a Wi-Fi; el tope es el almacenamiento. [L5]
- Tidal/Deezer: **nada oficial encontrado**; terceros citan 5 dispositivos offline en Tidal [FS]. [L11]
- No se encontró confirmación previa para listas grandes en ninguna app.

**Recomendación Melora**
- Ninguno de esos límites aplica (son del dispositivo). Wi-Fi solo tendría sentido para un futuro offline en el móvil, otro tema.
- **No poner tope de tamaño**: D-82 §10 lo prohíbe expresamente («máximo 50…»).
- El único límite legítimo es el de D-210: **cada canción externa cuenta contra el tope diario de descargas desde búsqueda**. Lo abierto es la confirmación cuando la lista lo supera (pregunta P3).

## 4. Liked Songs

**Hallazgos**
- Spotify: la página oficial **no menciona** Liked [OF, por ausencia] [L1]. [FS] Liked tiene su toggle de descarga como una playlist; con él activo, lo nuevo se descarga y lo que se quita del like sale de descargas [L3]. Descargar un álbum no añade sus pistas a Liked [L3].
- Apple Music [FS]: el equivalente es el ajuste global de biblioteca, no por lista [L6].
- Finamp (Jellyfin) [FS, agosto 2024, puede haber cambiado]: botones de un clic «descargar playlist / todas las playlists / todos los favoritos», sin auto-sync; AmpFin sí descarga lo añadido a una playlist descargada [L12].

**Recomendación Melora**
- Liked usa el mismo mecanismo que el resto (D-210: un solo mecanismo para playlists, álbumes, Liked y álbumes de YTM guardados).
- Auto-pedir lo que se marca con like **después** es la misma decisión que P1 aplicada a Liked, o bien un ajuste global estilo Apple (pregunta P2). Si se activa, cada like sobre una pista no disponible pasa a ser una petición de descarga implícita y debe contar contra el tope diario.

## 5. Analogías self-hosted

- **Lidarr** [OF]: monitorizar ≠ buscar. Monitorizar marca qué se quiere; la búsqueda se dispara por RSS (solo novedades) o a mano (lo que falta). `Monitor New Items = All/New/None` es el equivalente directo de «mantener esta lista sincronizada». [L7][L9]
- **Jellyplist** [FS]: sincroniza playlists de Spotify en Jellyfin, empareja con la biblioteca y **descarga lo que falta con spotDL**; archivado. Es la analogía más literal de Melora. [L13]
- **Navidrome/Subsonic, Plex, Jellyfin**: no adquieren música; solo escanean la biblioteca. La «descarga» de sus clientes es offline en dispositivo (Finamp, Symfonium). No aportan modelo de adquisición. [L12]

## Preguntas para el owner

- **P1 · One-shot o persistente.** (a) One-shot: «Download all» pide lo que falta **ahora** (D-82 tal cual). (b) Persistente estilo Spotify/YTM/Lidarr: la lista queda «seguida» y lo que se le añada después se pide solo; apagarlo retira tu interés, **nunca borra audio**. Recomendación: **(a) para M14**, (b) como evolución con ADR si se quiere; (b) es concepto nuevo, no ampliación.
- **P2 · Liked auto.** ¿Las pistas que se marcan con like después se piden solas? (a) No; (b) solo si Liked tiene el «seguir» activo (estilo Spotify); (c) ajuste global del usuario, desactivado por defecto (estilo Apple). Recomendación: depende de P1; si P1 = (a), entonces **(a)**.
- **P3 · Confirmación frente al tope diario.** No hay tope de tamaño (D-82 §10). ¿Se avisa antes de lanzar una lista cuyas pistas externas superan lo que queda del tope diario? Recomendación: **confirmar solo en ese caso**, diciendo cuántas entran hoy y que el resto queda en cola/diferido; ninguna app de referencia lo hace, así que es **solución propia**.

## Enlaces

- [L1] [OF] Spotify, Listen offline: https://support.spotify.com/us/article/listen-offline/
- [L2] [FS] https://community.spotify.com/t5/Android/Downloaded-playlists-that-update-automatically-effect-on-song/m-p/1485056/highlight/true
- [L3] [FS] https://community.spotify.com/t5/Your-Library/Downloading-liked-songs/m-p/5341548
- [L4] [FS] https://community.spotify.com/t5/Android/Automatically-download-new-playlists-and-updated-playlists/td-p/171380
- [L5] [OF] YouTube Music, Download music & podcasts (verificado en página el 2026-10-19): https://support.google.com/youtubemusic/answer/6313535?hl=en
- [L6] [FS] https://iphonelife.com/content/how-to-automatically-download-songs-added-to-your-apple-music-library
- [L7] [OF] Lidarr Library (fuente del wiki): https://raw.githubusercontent.com/Servarr/Wiki/master/lidarr/library.md · https://wiki.servarr.com/lidarr/library
- [L8] [FS] https://community.spotify.com/t5/iOS-iPhone-iPad/Playlist-download-stuck-on-waiting/td-p/4876738 · https://community.spotify.com/t5/Desktop-Windows/Large-playlist-perpetually-quot-Waiting-quot-for-download/m-p/1610366/highlight/true
- [L9] [OF] Lidarr FAQ (vía extractos de buscador; la página no cargó directamente): https://wiki.servarr.com/lidarr/faq
- [L10] [OF] Lidarr Wanted y Calendar (ídem): https://wiki.servarr.com/lidarr/wanted · https://wiki.servarr.com/lidarr/calendar
- [L11] [FS] https://www.cordcutters.com/can-you-play-music-offline-tidal
- [L12] [FS] https://forum.jellyfin.org/t-sync-downloaded-music-with-the-server · https://github.com/gnattu/ampfin
- [L13] [FS] https://selfhostyourself.com/services/jellyplist
