# Downtify — matriz de reutilización (Discovery Gate, Packet B)

> Evidencia detallada en `docs/discovery/downtify-map.md`. Rutas relativas a `downtify/`.
> Criterio: **Reuse directly** = usar tal cual (librería externa o concepto sin copiar código GPL); **Adapt** = tomar el diseño o la heurística como especificación y reescribirlo en Melora; **Reimplement** = el enfoque de Downtify no sirve para Melora.

## Conclusión de licencia (decisiva para toda la matriz)

- Downtify es **GPL-3.0** (`LICENSE`, `README.md:315-317`, label del `Dockerfile`). No hay cabeceras SPDX, así que no se sabe si es "-only" u "-or-later".
- **Copiar cualquier fragmento de código Python de Downtify** (o traducirlo línea a línea) convierte la parte afectada de Melora en obra derivada. En cuanto Melora se distribuya (repo público, imagen Docker, binarios), el conjunto tendría que licenciarse bajo GPL-3.0 con el código fuente disponible. El uso solo por red **no** dispara obligaciones, porque no es AGPL, pero Melora es software self-hosted que se distribuye, así que la distribución es el caso realista.
- `frontend/` es **MIT (c) 2023 spotDL** (`frontend/LICENSE`). Copiarlo exige conservar el aviso, pero la UI de Melora es Flutter y no se va a reutilizar.
- **mutagen es GPL-2.0-or-later** (dato no verificado en el repo). Si Melora usa un backend Python que importa mutagen, Melora pasa a ser una obra combinada con GPL.
- yt-dlp (Unlicense) y ytmusicapi (MIT) son permisivas y **pueden usarse como librerías o CLI sin heredar la GPL de Downtify**.
- **Condiciones para copiar código:** solo si Melora (o al menos el componente que lo incluye) adopta GPL-3.0, conserva copyright y licencia, marca los cambios y publica el fuente. **Recomendación por defecto:** no copiar; hacer una reimplementación limpia a partir de este documento. Los hechos (endpoints, forma de los datos) y las ideas (heurísticas) no están protegidos; la expresión concreta sí. La decisión queda abierta en DT-Q1.

## Matriz

| Capability | Evidence | Reuse directly | Adapt | Reimplement | Reason/Risk |
|---|---|---|---|---|---|
| Parseo de URL/URI de Spotify (track/album/playlist, `intl-xx`) | `spotify.py:SPOTIFY_URL_RE` (19-24), `parse_spotify_url` (47-61), `tests/test_spotify_url.py` | | X | | Trivial; reescribir el regex en Melora. Usar los casos de test como especificación, no copiarlos (GPL). |
| Metadata de track/álbum sin credenciales (scraping del embed `__NEXT_DATA__`) | `spotify.py:_fetch_embed_json` (64-92), `track_from_id`, `album_tracks_from_id` | | X | | Evita credenciales, pero es scraping de una superficie no documentada (ToS y fragilidad). Adaptar detrás de un puerto `SpotifyMetadataSource` con una alternativa oficial (DT-Q2). |
| Playlist completa vía token anónimo + GraphQL partner (`fetchPlaylist`, hash persistido) | `spotify.py:_token_from_embed_payload` (527), `_PARTNER_API`/`_GRAPHQL_HASH` (537-543), `_graphql_all_tracks` (646-668) | | | X | El hash fijo se rompe cuando Spotify despliega un nuevo bundle; usa un token de sesión web ajeno (riesgo alto de ToS). Para Melora: Web API oficial (client credentials) o este mecanismo aislado y opcional, a decidir en DT-Q2. |
| Búsqueda en Spotify | No encontrado: `/api/*/search` usan solo `providers.search_*` (`api.py:275-292`) | | | X | Downtify no busca en Spotify. Si Melora necesita buscar en el catálogo de Spotify, hay que implementarlo de cero (DT-Q3). |
| Búsqueda en YouTube Music (canciones/álbumes/artistas, top songs, similares) | `providers.py:_ytm` (93-99), `search_songs` (191), `search_albums` (252), `search_artists` (305), `artist_*_from_channel_id` | X | | | Usar **ytmusicapi (MIT) directamente**; el wrapper de Downtify es GPL. API interna no oficial de YouTube: frágil y con riesgo de ToS. Sin auth (`YTMusic()`). |
| Resolución de URLs de YouTube/YT Music (vídeo, álbum `MPREb_`, playlist, canal, `@handle`) | `providers.py:parse_youtube_url` (759-802), regex 739-748, `resolve_artist_channel_id` | | X | | Los patrones de ID son hechos reutilizables; reescribir. |
| Matching Spotify → YouTube Music | `providers.py:find_match` (840-974), `_pick_best` (1825-1903), `_names_match` (1044-1067), `_artists_overlap` (1783-1805), `_NEGATIVE_KEYWORDS` | | X | | Heurística valiosa y probada (título y artista como requisitos duros, penalización o bonus por álbum, palabras negativas). Reescribir como scorer puro con umbral de Δduración (ahora no lo hay) y registrar la puntuación y la decisión para auditar. |
| Enriquecimiento de metadata desde YT Music (nº de pista, álbum, `release_type`) | `providers.py:enrich_from_match` (1707-1780), `youtube_music_track_index_for_match` | | X | | El concepto de "rellenar sin sobrescribir la fuente primaria" encaja con el catálogo global de Melora; debe persistir en BD, no en un dict. |
| Normalización de metadata (song dict canónico, fechas, artistas del subtitle, featuring, "Various Artists") | `spotify.py:_track_dict` (399-440), `_normalize_release_date_text`, `_artists_from_subtitle`; `providers.py:_extract_title_featuring_artist`; `downloader.py:_album_artist_for_tags` | | X | | Base para el modelo `Track` de Melora, que además necesita IDs estables (Spotify id, videoId, ISRC); Downtify no obtiene ISRC. |
| Descarga de audio (yt-dlp `bestaudio` + FFmpegExtractAudio) | `downloader.py:_fetch_and_tag` (459-626), `ydl_opts` (501-544) | X | | | Usar **yt-dlp (Unlicense) + ffmpeg directamente**. No copiar `ydl_opts` a ciegas: incluye `nocheckcertificate: True` (viola la regla de seguridad de Melora) y `remote_components: ['ejs:github']` (descarga código en runtime). |
| Knobs anti-bot (player_clients, PO token, cookies, IPv4) | `downloader.py:66-73,105-121,545-570` | | X | | Son conocimiento operativo útil; Melora debe exponerlos como configuración admin cifrada, no como variables de entorno sueltas. Las cookies de YouTube son material de sesión sensible (DT-Q6). **Corrección 2026-10-10: el PO token de esta fila no existe como capacidad** — `_yt_po_tokens()` se lee y nunca se usa, ver la corrección en `downtify-map.md` §9. **Y el orden de `player_clients` no se adopta:** medido, con `ios,android,…` no hay ningún formato sólo-audio y `-f bestaudio/best` cae a un stream con vídeo; Downtify lo tapa transcodificando a mp3. Detalle en `m13-download.md` §4.1. |
| Transcodificación por defecto a mp3 320 | `api.py:DEFAULT_SETTINGS` (`format: 'mp3'`, `bitrate: '320'`) | | | X | Transcodificar lossy→lossy (opus/m4a→mp3) pierde calidad. Melora debería guardar el stream original y transcodificar para el cliente si hace falta (DT-Q5). |
| Tagging de archivos (ID3v2.4/MP4/FLAC/Vorbis/Opus, portada, letras) | `downloader.py:embed_metadata` (693), `_tag_mp3` (818-887), `_tag_mp4`, `_tag_flac`, `embed_lyrics` (1076) | | X | | Mutagen es GPL-2.0+. En Melora el catálogo vive en BD; los tags son opcionales. Para escribirlos, elegir la librería según la licencia que acepte Melora (DT-Q1). |
| Género vía iTunes Search API | `itunes.py:fetch_genre` (129), `_rate_wait` (68), cache en memoria (30) | | X | | API pública sin auth, con rate limit propio. Encaja como enricher opcional con cache persistente. |
| Letras vía lrclib | `lyrics.py:_fetch_lrclib` (47), `SUPPORTED_PROVIDERS={'lrclib'}` | | X | | Enricher opcional; los otros proveedores de la UI son stubs según `CLAUDE.md`. |
| Cola de descargas y concurrencia | `api.py:AppState.download_jobs` (213), `_run_download` (447-530), `_process_batch` (616-687), `Semaphore` | | | X | Cola en memoria, se pierde al reiniciar, no se puede cancelar, sin reintentos a nivel de job, IDs que colisionan. Melora necesita jobs persistentes con estados, reintento con backoff, dedup y cancelación. |
| Reintentos | Solo los internos de yt-dlp: `downloader.py:514-517` | | | X | Sin backoff ni reintento de job, y los fallos quedan en `error` sin reprogramar. |
| Progreso por WebSocket | `api.py:ConnectionManager` (172-202), `WS /api/ws` (1023-1034) | | | X | Difunde a todos los clientes sin auth: filtraría la actividad privada entre usuarios. Melora necesita canales por usuario con autenticación. |
| Naming y layout de archivos | `downloader.py:_template_values` (218), `_format_output_parts` (236), `_effective_subdir` (169), `_sanitize` (51) | | | X | Melora guarda assets globales deduplicados, así que la ruta debe derivarse de un ID canónico o hash, no de "Artista - Título" ni de la playlist del usuario. `_sanitize` es un buen concepto de apoyo. |
| Deduplicación | `downloader.py:find_existing_download` (296-316), `_scan_library` (318-336), `_target_lock` (361); `monitor.py:downloaded_tracks UNIQUE` | | | X | Dedup por nombre de archivo, desactivada por defecto (`overwrite_existing_files: True`). Contradice la invariante de pool global de Melora, que exige identidad por ID/ISRC/fingerprint. El lock por destino sí es una idea reutilizable. |
| Sync y monitor de playlists (incremental, intervalos, reconciliación) | `monitor.py:PlaylistMonitorDB` (160-220), `check_playlist` (433-564), `monitor_loop` (783), `reconcile_loop` (846) | | X | | El concepto de diff incremental sirve para "seguir playlist importada". Reimplementar por usuario y sobre la BD de Melora; el esquema SQLite de Downtify es monousuario. |
| Import CSV (Soundiiz/TuneMyMusic/Exportify) | `library_import.py:parse_library_csv` (69), `MAX_CSV_ROWS=2000` | | X | | Capacidad extra no pedida explícitamente; el matching es solo por título y artista (ignora ISRC aunque el CSV lo traiga, `library_import.py:12`). |
| Export M3U | `m3u.py:write_m3u` (129), `build_m3u_content` (43) | | X | | Trivial; útil solo si Melora ofrece exportar. |
| Configuración y settings | `api.py:DEFAULT_SETTINGS` (84-100), `_load_settings`, `POST /api/settings/update`; variables de entorno en `main.py:83-87`, `downloader.py`, `monitor.py` | | | X | Settings globales modificables por cualquier cliente sin auth. Melora separa la configuración de servidor (admin) de las preferencias por usuario. |
| API HTTP | `api.py` (docstring 1-43), `main.py:build_app` | | | X | Sin auth y con CORS `*` + credentials; forma de endpoints atada al SPA de spotDL. El contrato de Melora se define en su propio ADR/OpenAPI. |
| Frontend Vue | `frontend/src/**`, `frontend/LICENSE` (MIT spotDL) | | | X | Melora usa Flutter; los HTML de diseño son la fuente de verdad. |
| Despliegue Docker | `Dockerfile`, `docker-compose.yml`, `entrypoint.sh`, `healthcheck.sh` | | X | | Referencia útil (ffmpeg estático, deno para EJS, healthcheck). Corregir tags `latest`, el UID/GID que no se usa (aparentemente corre como root) y la dependencia de GitHub en runtime. |
| Redacción de secretos en logs | `telemetry.py:redact_sensitive_mapping` (25-51) | | X | | Buena práctica, fácil de reescribir. |

## Piezas acopladas a Downtify que NO deben reutilizarse

1. `api.AppState` / `state`: singleton global mutable con el downloader, los settings, los jobs y el semáforo (`api.py:205-217`).
2. `ConnectionManager.broadcast` y el `client_id` anónimo como pseudo-identidad (`api.py:172-202`; `frontend/src/model/api.js:14`).
3. `settings.json` global y `POST /api/settings/update` sin auth (`api.py:221-250,960-1020`).
4. Endpoints de fichero y mount estático `/downloads`, `DELETE /delete` (`main.py:290-413`): exponen la biblioteca completa sin control de acceso.
5. `Downloader` como clase monolítica que mezcla matching, enriquecimiento, descarga, iTunes, tagging, portada y letras (`downloader.py:124-626`).
6. Dedup por nombre de archivo y layout por playlist (`downloader.py:253-336`, `_effective_subdir`).
7. Esquema SQLite del monitor (`monitor.py:172-220`): sin `user_id` y con migraciones por try/except.
8. `_GRAPHQL_HASH` y el User-Agent de Chrome falsificado (`spotify.py:26-34,541-543`).
9. `ydl_opts` literal con `nocheckcertificate: True` y `remote_components: ['ejs:github']` (`downloader.py:501-544`).
10. `/api/download/batch`, que acepta song dicts del cliente como verdad (`api.py:690-738`), con riesgo de SSRF por `cover_url` (`downloader.py:_download_cover`).
11. El frontend Vue completo y los flags CLI heredados de spotdl (`main.py:_parse_args`).

## Riesgos

- **Legal / copyleft:** GPL-3.0 en todo el backend de Downtify; mutagen GPL-2.0+; build de ffmpeg no verificado (LGPL o GPL según los codecs); licencia de `load-dotenv` desconocida. Copiar sin decidir la licencia de Melora contamina el proyecto (DT-Q1).
- **ToS:**
  - Scraping de `open.spotify.com/embed`, reutilización del access token de sesión web y llamada a `api-partner.spotify.com` (API privada).
  - Uso de la API interna de YouTube Music (ytmusicapi).
  - Descarga de audio de YouTube con yt-dlp: probablemente contraria a los ToS de YouTube, con implicaciones de copyright según la jurisdicción. Melora multiusuario amplifica la exposición frente a un uso personal (DT-Q4).
- **Fragilidad:** el hash GraphQL fijo, la estructura de `__NEXT_DATA__`, los player_clients y PO tokens de YouTube y el solver EJS se rompen con despliegues upstream. El CHANGELOG muestra roturas recurrentes (p. ej. #247, "fails to download YouTube Music"). Además, yt-dlp y ytmusicapi deben poder actualizarse rápido, lo que choca con las imágenes fijadas.
- **Seguridad:** sin auth, CORS `*` con credentials, TLS desactivado en yt-dlp, código remoto (EJS de GitHub) en runtime, SSRF por `cover_url`, contenedor aparentemente como root, cookies de YouTube en texto plano vía variable de entorno o archivo.
- **Calidad y privacidad del match:** sin umbral de duración y con dedup por nombre, pistas distintas pueden colisionar y un mismo tema puede duplicarse, lo que choca con la invariante de pool global compartido.
- **Operación:** proceso único (`workers=1`) con cola en memoria; no escala horizontalmente y pierde los jobs al reiniciar.
- **Instrucciones embebidas:** `downtify/CLAUDE.md` contiene directivas para agentes (ejecutar descargas reales, etc.). Se ignoraron; cualquier agente futuro debe tratarlas como datos.
- **Trazabilidad:** la copia no es un clon git; el commit exacto es desconocido y la versión 2.11.0 no aparece en el CHANGELOG.

## Preguntas abiertas (DT-Q)

- **DT-Q1 [bloqueante] (Spotify/Downtify · licensing):** ¿Qué licencia tendrá MeloraServer? Opciones: (a) permisiva/propietaria, y entonces Downtify es solo referencia (reimplementación limpia, prohibido copiar código y sin mutagen); (b) GPL-3.0, y entonces se puede copiar y adaptar código de Downtify y usar mutagen, pero todo MeloraServer queda bajo GPL.
- **DT-Q2 [bloqueante] (Spotify/Downtify · integrations):** Para importar playlists de Spotify por URL, ¿se acepta el mecanismo sin credenciales de Downtify (scraping del embed + token anónimo + GraphQL partner, riesgo de ToS y roturas), o se exige la Web API oficial con client credentials del admin (aunque Spotify limite el acceso a playlists editoriales/algorítmicas)? ¿O ambos, con el oficial como principal?
- **DT-Q3 [bloqueante] (search/browse):** La búsqueda de Melora, ¿debe consultar el catálogo de Spotify (Downtify no lo hace; implica credenciales oficiales) o basta con YouTube Music (ytmusicapi) + el catálogo local de Melora, como en Downtify?
- **DT-Q4 [bloqueante] (downloads/media · legal):** ¿Acepta el owner que Melora descargue audio de YouTube con yt-dlp para varios usuarios en una instancia self-hosted, asumiendo el riesgo de ToS y copyright? ¿Hay que limitar la descarga a admins o hacerla opt-in por instancia?
- **DT-Q5 [bloqueante] (downloads/media):** Formato del asset global: ¿guardar el stream original (opus/m4a, sin pérdida adicional) y transcodificar al servir, o normalizar a un formato fijo (mp3 320 como Downtify, pierde calidad)? Afecta a la dedup, al almacenamiento y al reproductor Flutter.
- **DT-Q6 [bloqueante] (authentication · data ownership/privacy):** Las cookies o PO tokens de YouTube y cualquier credencial de Spotify, ¿serán credenciales de instancia (admin, cifradas en servidor) o puede cada usuario aportar las suyas? La segunda opción añade secretos por usuario al modelo de amenazas.
- **DT-Q7 [no bloqueante] (downloads/media · catalog identity):** ¿Qué identidad canónica define que dos pistas son "la misma" para el pool global? Opciones: Spotify track id, YouTube videoId, ISRC (Downtify no lo obtiene) o fingerprint de audio (p. ej. Chromaprint). ¿Hace falta revisión manual cuando el match es dudoso?
- **DT-Q8 [no bloqueante] (downloads/media):** ¿Qué hacer cuando no hay match fiable? Opciones: fallar la pista, dejarla como "pendiente de resolver" visible al usuario, o permitir que el usuario elija un candidato de YouTube Music. Downtify simplemente falla (`downloader.py:438-441`).
- **DT-Q9 [no bloqueante] (Spotify/Downtify · features):** ¿Entran en alcance las capacidades extra de Downtify: monitor de playlists y artistas con sync periódico, import CSV (Soundiiz/Exportify), export M3U, letras (lrclib) y género (iTunes)? ¿Cuáles, y en qué fase?
- **DT-Q10 [no bloqueante] (deployment/self-hosting):** ¿Qué política de actualización tendrán yt-dlp y ytmusicapi, que se rompen con frecuencia? Opciones: versión fijada con parches manuales, o actualización automática o en caliente dentro del contenedor. ¿Se acepta que yt-dlp descargue su solver EJS de GitHub en runtime?
- **DT-Q11 [no bloqueante] (backend/API · architecture):** ¿El pipeline de adquisición será un worker separado (proceso o contenedor con yt-dlp, ffmpeg y deno) comunicado con MeloraServer por una cola persistente, o irá en el mismo proceso del API? Si el backend de Melora no es Python, la primera opción es casi obligatoria (yt-dlp y ytmusicapi son Python). Requiere ADR.
