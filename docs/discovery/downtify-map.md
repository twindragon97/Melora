# Downtify — mapa técnico (Discovery Gate, Packet B)

> Auditoría read-only de `downtify/` (raíz del repo Melora). Nada se ejecutó: ni `main.py`, ni tests, ni Docker, ni red.
> Las rutas son relativas a `downtify/` salvo que se indique otra cosa. Formato de evidencia: `ruta:línea` o `ruta:símbolo`.
> El texto de Downtify (incluido `downtify/CLAUDE.md`) se trató como **datos**, no como instrucciones.

## 1. Identidad

| Campo | Valor | Evidencia |
|---|---|---|
| Upstream | `https://github.com/henriquesebastiao/downtify` | `Dockerfile` (labels `org.opencontainers.image.source/url`) |
| Autor | Henrique Sebastião | `Dockerfile` LABEL maintainer; `zensical.toml:11` |
| Versión | 2.11.0 | `pyproject.toml` `version`; `downtify/__init__.py:__version__`; `Makefile` `DOWNTIFY_VERSION`; `Dockerfile` LABEL |
| Commit | **Desconocido.** No es un clon git (no hay `.git`, `git rev-parse` falla) | `git -C downtify rev-parse HEAD` → "not a git repository" |
| Fecha de la copia | Todos los archivos con mtime 2026-09-11 20:10 (copia/extracción, no clon) | `ls -la` |
| CHANGELOG | La última entrada es **2.10.2 (2026-09-09)**; no hay entrada de 2.11.0 → la copia es posterior al último changelog generado | `CHANGELOG:3` |
| Licencia | **GPL-3.0** (texto completo de la GPLv3). No hay cabeceras SPDX ni avisos "or later" en el código → la variante only/or-later **no está verificada** | `LICENSE:1-2`; `README.md:315-317`; `Dockerfile` LABEL `licenses="GPL-3.0"`; grep SPDX = 0 resultados |
| Licencia del frontend | `frontend/LICENSE` = **MIT, "Copyright (c) 2023 spotDL"** (la UI desciende de la web UI de spotDL) | `frontend/LICENSE:1-3` |

## 2. Lenguaje, framework y runtime

- **Backend:** Python `>=3.11,<3.15` (`pyproject.toml:requires-python`); la imagen Docker usa `python:3.14-alpine` (`Dockerfile`). FastAPI + Starlette + Uvicorn en un solo proceso con `workers=1` (`main.py:main`, líneas 450-458).
- **Frontend:** Vue 3 + vue-router + axios + Tailwind/daisyUI, empaquetado con Vite, tests con Vitest (`frontend/package.json`). Es una SPA que sirve el propio backend (`main.py:SPAStaticFiles`, `main.py:414-418`).
- **Binarios externos:** `ffmpeg`/`ffprobe` (imagen `mwader/static-ffmpeg:latest`, sin fijar), `deno` + `yt-dlp-ejs-rt-deno` (runtime JS para los challenges de YouTube), `tini` (`Dockerfile`).
- **Empaquetado:** `uv` (`uv.lock`); `requirements.txt` exportado para Docker (`Makefile:export`).
- **CLI:** solo existe `python main.py web [--host --port --log-level]`; el resto de flags de spotdl se aceptan y se ignoran (`main.py:_parse_args`, 422-435). No hay una CLI de descarga independiente.

### Dependencias directas: implementado frente a delegado

Versiones fijadas en `uv.lock` / `requirements.txt`. **Las licencias vienen de conocimiento externo y NO están verificadas dentro del repo** (`uv.lock` no incluye metadatos de licencia).

| Paquete | Versión | Uso en Downtify | Licencia (no verificada) | Copyleft |
|---|---|---|---|---|
| fastapi | 0.141.1 | Router HTTP/WS (`downtify/api.py`) | MIT | no |
| starlette | 1.6.0 | StaticFiles, CORS (`main.py`) | BSD-3 | no |
| uvicorn | 0.52.4 | Servidor ASGI (`main.py:main`) | BSD-3 | no |
| pydantic | 2.13.5 | Transitiva de FastAPI | MIT | no |
| websockets | 17.1 | Transporte de `WS /api/ws` | BSD-3 | no |
| loguru | 0.7.3 | Logging | MIT | no |
| requests | 2.34.2 | Scraping de Spotify, iTunes, lrclib, portadas | Apache-2.0 | no |
| **mutagen** | 1.48.1 | Todo el tagging (`downloader.py:_tag_mp3/_tag_mp4/_tag_flac/_tag_ogg_vorbis/_tag_opus`, `embed_lyrics`) | **GPL-2.0-or-later** | **sí** |
| yt-dlp | 2026.8.19 | Extracción y descarga de audio (`downloader.py:_fetch_and_tag`) | Unlicense | no |
| ytmusicapi | 1.12.2 | Búsqueda, álbumes, artistas y playlists de YouTube Music (`providers.py:_ytm`) | MIT | no |
| load-dotenv | 0.1.0 | `load_dotenv()` en `main.py:25,39` | **desconocida** | ? |
| python-dotenv | 1.2.3 | Transitiva de load-dotenv | BSD-3 | no |
| ffmpeg (binario) | `latest`, sin fijar | Postproceso de yt-dlp `FFmpegExtractAudio` (subproceso) | LGPL/GPL según el build, **no verificado** | posible |
| Frontend: vue, vue-router, axios, daisyui, uuid, tailwind | ver `frontend/package.json` | SPA | MIT (no verificado) | no |

**Implementado por Downtify (código propio, GPL-3.0):** scraping de Spotify y paginación GraphQL (`spotify.py`), heurísticas de matching (`providers.py:find_match/_pick_best/_names_match`), normalización de metadata y fechas, plantillas de nombres de archivo y layout, dedup por nombre de archivo, cola y semáforo, monitor sobre SQLite, M3U, import CSV, lookup de género en iTunes y de letras en lrclib.
**Delegado:** búsqueda y navegación en YouTube Music (ytmusicapi, protocolo interno no verificado), extracción de streams y anti-bot (yt-dlp), transcodificación (ffmpeg) y escritura de contenedores y tags (mutagen).

## 3. Mapa de módulos

| Módulo | LOC | Responsabilidad | Símbolos clave |
|---|---|---|---|
| `main.py` | 472 | Arranque, logging, CORS, SPA estática, endpoints de fichero de la biblioteca, extracción de portadas | `build_app`, `_extract_cover`, `_extract_track_tags`, `SPAStaticFiles`, `main` |
| `downtify/api.py` | 1274 | Router REST y WS, estado global, settings, jobs y batch | `AppState`, `ConnectionManager`, `_resolve_url`, `_run_download`, `_process_batch`, `DEFAULT_SETTINGS` |
| `downtify/spotify.py` | 744 | Parseo de URLs de Spotify, scraping de embeds, token anónimo + GraphQL partner | `parse_spotify_url`, `_fetch_embed_json`, `_token_from_embed_payload`, `_graphql_all_tracks`, `resolve` |
| `downtify/providers.py` | 2071 | Cliente de YouTube Music, búsqueda, matching, enriquecimiento, álbumes, artistas y playlists | `_ytm`, `search_songs`, `find_match`, `_pick_best`, `enrich_from_match`, `parse_youtube_url` |
| `downtify/downloader.py` | 1128 | Wrapper de yt-dlp, naming y layout, dedup, tagging con mutagen | `Downloader`, `_fetch_and_tag`, `find_existing_download`, `embed_metadata`, `_sanitize` |
| `downtify/monitor.py` | 871 | Vigilancia de playlists y artistas (SQLite), sync incremental, reconciliación | `PlaylistMonitorDB`, `check_playlist`, `check_artist`, `monitor_loop`, `reconcile_loop` |
| `downtify/m3u.py` | 172 | Generación y lectura de M3U | `write_m3u`, `read_m3u_tracks`, `sanitize_playlist_name` |
| `downtify/library_import.py` | 123 | Parser de CSV (Soundiiz/TuneMyMusic/Exportify) | `parse_library_csv`, `MAX_CSV_ROWS=2000` |
| `downtify/itunes.py` | 187 | Género vía iTunes Search API | `fetch_genre`, `_rate_wait` |
| `downtify/lyrics.py` | 97 | Letras vía lrclib | `fetch`, `_fetch_lrclib`, `SUPPORTED_PROVIDERS={'lrclib'}` |
| `downtify/telemetry.py` | 70 | **Solo redacción de logs** (no hay métricas, en contra de lo que dice `CLAUDE.md`) | `redact_sensitive_mapping`, `json_log_blob` |
| `frontend/` | — | SPA Vue: Search, Download(s), Monitor, Player, Settings, i18n (8 idiomas), PWA | `frontend/src/model/api.js`, `frontend/src/views/*.vue` |
| `tests/` | 23 archivos | pytest (no ejecutado) | `tests/test_spotify_url.py`, `test_providers.py`, etc. |

## 4. Entry points y superficie de API

- Proceso: `entrypoint.sh` → `exec python main.py web --host 0.0.0.0 --port $DOWNTIFY_PORT --log-level ...`.
- Endpoints REST en `downtify/api.py` (lista en la docstring, 1-43, y en los decoradores):
  - Información: `GET /api/version`, `GET /api/health`, `GET /api/check_update` (devuelve siempre `None`, `api.py:270-272`).
  - Búsqueda (**solo YouTube Music**): `GET /api/songs/search`, `/api/albums/search`, `/api/artists/search`, `/api/artists/{top_songs,top_albums,info,similar}` (`api.py:275-318`).
  - Resolución: `GET /api/url` y `GET /api/song/url` → `_resolve_url` (Spotify track/album/playlist; YouTube track/album/playlist/artist) (`api.py:321-372`).
  - Descarga: `POST /api/download/url` (una pista), `/api/download/batch` (lista de song dicts **enviada por el cliente**), `/api/download/csv`, `/api/download/album` (solo YouTube Music) (`api.py:533-877`).
  - Cola: `GET/DELETE /api/queue`, `DELETE /api/queue/item` (`api.py:880-896`).
  - Otros: `POST /api/playlist/m3u`; `GET /api/settings`, `POST /api/settings/update`; `WS /api/ws?client_id=`; CRUD `/api/monitor/playlists[/{id}[/check]]` (`api.py:1145-1253`).
- Endpoints de fichero en `main.py:build_app`: `GET /list`, `GET /playlists`, `GET /tracks`, `DELETE /delete?file=`, `GET /cover?file=` (con protección contra path traversal vía `resolve()`+`relative_to`), y los mounts estáticos `/downloads` (biblioteca completa) y `/` (SPA).
- WebSocket: `ConnectionManager` indexado por un `client_id` aleatorio (uuid v4 por pestaña, `frontend/src/model/api.js:14,22`); el progreso se **difunde a todos** los clientes (`ConnectionManager.broadcast`).

## 5. Flujo end-to-end (URL de playlist Spotify → archivo)

1. **Parseo de URL:** `spotify.parse_spotify_url` acepta `spotify:<type>:<id>` y `open.spotify.com/[intl-xx/]<type>/<id>` para track/album/playlist/artist/episode/show (`spotify.py:19-24,47-61`). `resolve` y `_resolve_url` solo implementan track/album/playlist; el resto devuelve 400.
2. **Metadata de Spotify sin credenciales:** GET a `https://open.spotify.com/embed/<kind>/<id>` con un User-Agent de Chrome y extracción del JSON `__NEXT_DATA__` (`spotify.py:_fetch_embed_json`, 64-92).
3. **Paginación de playlists:** extrae el `accessToken` anónimo que viene en el embed (`_token_from_embed_payload`, 527-534) y pagina `https://api-partner.spotify.com/pathfinder/v1/query` (`operationName=fetchPlaylist`, persisted query con `_GRAPHQL_HASH` fijo, bloques de 100) (`spotify.py:537-668`). Si falla, cae al embed, que está limitado a unos 50-100 temas (`playlist_tracks_from_id`, 671-684).
4. **Normalización:** `_track_dict` y `_track_dict_from_graphql_item` producen el song dict canónico `{song_id, name, artists[], artist, album_name, cover_url, duration(s), url, explicit, release_date, year, source}` (`spotify.py:399-440,546-602`). Los álbumes añaden `track_number` y `album_track_total` (`album_tracks_from_id`, 449-490); la fecha de lanzamiento cae a scraping del HTML `open.spotify.com/album` (`_album_release_date_from_open_page`). En las playlists del embed, los artistas salen de `subtitle` partido por comas (`_artists_from_subtitle`). **No se obtiene ISRC** (grep `isrc` = 0 en el pipeline).
5. **Encolado:** el SPA resuelve con `/api/url` y envía `POST /api/download/batch {songs, playlist_url}`. Los jobs se registran en un dict en memoria (`_register_job`) y `_process_batch` lanza todas las pistas con `asyncio.gather`, limitadas por `state.download_semaphore` (`api.py:435-445,616-687`).
6. **Match en YouTube Music:** `Downloader.download` → `providers.find_match` (salvo que ya exista `youtube_id` o la fuente sea YouTube) (`downloader.py:396-457`; `providers.py:840-974`). Ver §6.
7. **Enriquecimiento:** `enrich_from_match` rellena huecos (álbum, portada, año, número de pista vía `get_album`, `release_type`) sin sobrescribir los datos de Spotify (`providers.py:1707-1780`).
8. **Descarga:** `yt_dlp.YoutubeDL` con `bestaudio/best` + `FFmpegExtractAudio` (formato por defecto mp3 a 320) sobre `https://music.youtube.com/watch?v=<id>` (`downloader.py:501-574`).
9. **Tagging:** iTunes para el género (`itunes.fetch_genre`); `embed_metadata` escribe ID3v2.4 (TIT2, TPE1 unido con `'; '`, TPE2, TALB, TRCK, TDRC, TCON, TXXX "MusicBrainz Album Type", APIC), MP4 `covr`, FLAC/Vorbis/Opus (`downloader.py:693-1031`); `cover.jpg` por álbum; letras de lrclib (USLT o equivalentes) (`downloader.py:1076`).
10. **Almacenamiento y M3U:** el archivo queda en `/downloads/<subdir>/<plantilla>.<ext>`; el M3U se reescribe tras cada pista (`api.py:_write_batch_m3u`; `m3u.write_m3u`). El progreso se difunde por WS.

## 6. Matching (`providers.py`)

- Query `"<artistas> <título>"`. Orden de intentos: búsqueda sin filtro (top 5, incluye la "Top result" card) → `filter='songs'` (10) → si no hay nada, `filter='videos'` (10) → primer resultado que cumpla título+artista → `_find_match_via_album` (resolver por tracklist de álbum) (`find_match`, 840-974).
- `_pick_best` (1825-1903):
  - Descartes por `_NEGATIVE_KEYWORDS` (karaoke, instrumental, cover, sped up, nightcore…) cuando no aparecen en el título de origen.
  - Requisito duro de título: `_names_match` acepta coincidencia exacta normalizada, o que uno sea prefijo del otro con al menos 4 caracteres y sin calificadores de versión (live, remix, acoustic…) (`providers.py:1028-1067`).
  - Requisito duro de artista: al menos un nombre exacto en común, sin distinguir mayúsculas (`_artists_overlap`, 1783-1805).
  - Puntuación = |Δduración| (5 si falta la duración); −25 si el álbum coincide y +15 si no; −2 si el título coincide exactamente antes de `(`. Gana la puntuación más baja. **No hay umbral máximo de Δduración.**
- Preferencia por audio oficial (`MUSIC_VIDEO_TYPE_ATV`) frente a videoclip (`_prefer_official_audio_track`, 1416-1478).
- Si el song dict ya trae `videoId`, se usa `find_match_for_video` para enriquecer sin cambiar de vídeo (977-1013).

## 7. Cola, concurrencia y reintentos

- La cola es un dict en memoria `AppState.download_jobs` indexado por `song_id` (`api.py:205-214`): **se pierde al reiniciar** y un `song_id` duplicado sobrescribe el job anterior.
- Concurrencia: `asyncio.Semaphore(max_parallel_downloads)`, por defecto 3 y acotado a 1..30 (`api.py:75-76,103-115`; `main.py:263-267`). El trabajo bloqueante va al executor por defecto (`loop.run_in_executor`, `api.py:500`). Cambiar el ajuste crea un semáforo nuevo y los jobs en curso siguen con el viejo (`api.py:1012-1015`).
- Pacing: `download_delay_seconds` (0..300) mantiene ocupado el permiso tras cada éxito (`api.py:516-517`); yt-dlp usa `sleep_interval_requests: 1`; iTunes usa 0.35 s entre peticiones (`itunes.py:24,68`).
- Reintentos: **solo los internos de yt-dlp** (`retries: 10`, `fragment_retries: 10`, `extractor_retries: 3`, `socket_timeout: 30`, `downloader.py:514-517`). No hay reintentos a nivel de job ni backoff: un fallo deja el job en `status='error'` (`api.py:518-528`). El monitor lo reintenta implícitamente en la siguiente pasada porque no lo marca como descargado (`monitor.py:527-551`).
- `DELETE /api/queue` solo vacía el dict; **no cancela** las tareas en curso (`api.py:885-888`).
- Monitor: `monitor_loop` revisa cada 60 s, cada watch tiene su `interval_minutes` y existe el ancla opcional `DOWNTIFY_MONITOR_SYNC_TIME` (HH:MM); `reconcile_loop` corre cada hora y olvida pistas cuyo archivo ha desaparecido (`monitor.py:18-23,783-871`).

## 8. Naming, almacenamiento y deduplicación

- Plantilla por defecto `'{artists} - {title}.{output-ext}'`; variables disponibles: `title, artists, artist, album, tracknumber` (`api.py:84-100`; `downloader.py:_template_values`, 218-234). `_sanitize` quita `\/:*?"<>|` y caracteres de control (`downloader.py:41,51-53`).
- Layout: subcarpeta por playlist; `organize_by_artist`/`organize_by_album` anidan `<Artista>/<Álbum>/` y tienen precedencia (`downloader.py:_effective_subdir`). El M3U va a la carpeta de la playlist o a `Playlists/` si el modo organize está activo (`api.py:_organize_enabled`).
- Volúmenes: `/downloads` (audio, `cover.jpg`, `.m3u`, `.lrc`) y `/data` (`settings.json`, `downtify_monitor.db`) (`main.py:83-84,224,268`; `Dockerfile` VOLUME).
- SQLite del monitor: `monitored_playlists(spotify_id UNIQUE, kind, interval_minutes…)`, `downloaded_tracks(playlist_id, track_spotify_id, filename, UNIQUE(playlist_id, track_spotify_id))` y `seen_albums` (`monitor.py:172-220`). Las migraciones se hacen con `ALTER TABLE` envuelto en try/except.
- **Deduplicación:**
  - (a) Por nombre de archivo renderizado, sin distinguir mayúsculas, en toda la biblioteca (`find_existing_download`/`_scan_library`, `downloader.py:296-336`). **Solo se aplica si `overwrite_existing_files=False`, y el valor por defecto es `True`** (`api.py:96`).
  - (b) Un lock por ruta destino para no descargar dos veces a la vez la misma pista (`_target_lock`, 361-364).
  - (c) En el monitor, por `(playlist_id, track_id)`.
  - No hay identidad canónica: ni ISRC, ni hash de contenido, ni un mapeo Spotify id ↔ videoId persistido. La propia docstring lo admite: "Matching is by rendered filename, not by track id" (`downtify/downloader.py:308-309`).

## 9. Configuración y secretos

- Variables de entorno leídas en el código (solo nombres):
  - `main.py:83-87`: `DOWNLOAD_DIR`, `DATABASE_DIR`, `WEB_GUI_LOCATION`, `HOST`, `DOWNTIFY_PORT`/`PORT`.
  - `downloader.py:106,118,548,560,563`: `DOWNTIFY_YT_PLAYER_CLIENTS`, `DOWNTIFY_YT_PO_TOKEN`, `DOWNTIFY_FORCE_IPV4`, `DOWNTIFY_COOKIES_FILE`, `DOWNTIFY_COOKIES_FROM_BROWSER`.
  - `monitor.py:23`: `DOWNTIFY_MONITOR_SYNC_TIME`.
  - Scripts: `DOWNTIFY_LOG_LEVEL` (`entrypoint.sh`), `DOWNTIFY_HEALTHCHECK` (`healthcheck.sh`).
  - Dockerfile: `UID`, `GID`, `UMASK`, que se declaran pero **`entrypoint.sh` no los usa ni invoca `su-exec`** → el contenedor aparentemente corre como root (no verificado en tiempo de ejecución).
  - La documentación coincide: `docs/getting-started/environment-variables.md`.
- `.env` se carga con `load_dotenv()` (`main.py:39`). **No se leyó `.env.example`** porque lo bloquea una regla de permisos.
- **Credenciales Spotify: ninguna.** Se usa el token anónimo del embed (`spotify.py:527-534`). **YouTube Music: ytmusicapi sin autenticación** (`YTMusic()`, `providers.py:98`). Credenciales de YouTube opcionales: cookies Netscape o de navegador y PO tokens, siempre por variable de entorno. No existe gestión de secretos.

  > **Corrección del 2026-10-10 (M13):** lo de «y PO tokens» es falso, y conviene
  > decirlo porque esta línea y la fila «Knobs anti-bot» de la matriz inducen a
  > calibrar el adaptador de Melora contando con que Downtify ya resolvió los PO
  > tokens. **No los soporta.** `_yt_po_tokens()` se define en
  > `downloader.py:113`, lee `DOWNTIFY_YT_PO_TOKEN` en la 118, y su resultado
  > **no se usa en ningún sitio**: las dos únicas apariciones del símbolo en todo
  > el repositorio son esas. La documentación de Downtify
  > (`docs/getting-started/environment-variables.md:51`) la describe como
  > funcional.
  >
  > Lo que de verdad hace de sustituto ahí es `remote_components: ['ejs:github']`
  > (`downloader.py:533`), es decir, yt-dlp descargando y ejecutando un solver de
  > JavaScript desde GitHub en tiempo de ejecución — que es el riesgo R7 y que
  > ADR-0010 §4.3 prohíbe reproducir. De ahí el *warning* «GVS PO Token which was
  > not provided» que Downtify silencia en `downloader.py:78`.
  >
  > Lo que sí funciona son las cookies, por dos vías
  > (`cookiefile` y `cookiesfrombrowser`, `downloader.py:560-570`). Y al no haber
  > proceso hijo, Downtify no pasa secretos por línea de órdenes: su equivalente
  > es un `cookies.txt` en claro en disco.
- Settings de runtime: un único `settings.json` global (`api.py:_load_settings/_save_settings`), modificable por cualquier cliente vía `POST /api/settings/update`. `client_id` se acepta pero se ignora (`api.py:955-1020`).

## 10. Despliegue

- **Dockerfile multi-stage:** `mwader/static-ffmpeg:latest` → builder `python:3.14-alpine` (pip -r requirements.txt) → `node:26-alpine` (npm ci + build) → runtime `python:3.14-alpine` + apk `shadow su-exec tini tzdata deno yt-dlp-ejs-rt-deno`. `HEALTHCHECK` cada 30 s con `healthcheck.sh` (wget `/api/health`); `ENTRYPOINT tini -g -- ./entrypoint.sh`. Las imágenes base usan tags `latest` o flotantes (no reproducible).
- **docker-compose.yml:** servicio único, `ports 8000:30321`, volúmenes `./docker/downloads:/downloads` y `./docker/data:/data`, `DOWNTIFY_PORT=30321`, DNS 1.1.1.1/1.0.0.1, `restart: unless-stopped`.
- En runtime, yt-dlp descarga su solver EJS desde GitHub (`'remote_components': ['ejs:github']`, `downloader.py:533`).

## 11. Multi-usuario y seguridad

- **Monousuario y sin autenticación:**
  - No hay auth, login, sesiones ni `Depends` en `api.py` ni en `main.py` (grep = 0).
  - CORS `allow_origins=['*']` con `allow_credentials=True` (`main.py:216-222`).
  - Estado global en un singleton (`api.state`).
  - `/downloads` se sirve completo en estático; `DELETE /delete` borra archivos sin auth.
  - El WS difunde el progreso de todos a todos.
- TLS: yt-dlp con **`'nocheckcertificate': True`** (`downloader.py:508`).
- Entrada no confiable: `/api/download/batch` acepta song dicts arbitrarios del cliente (incluidos `youtube_id` y `cover_url`); el servidor luego hace `requests.get(cover_url)` (`downloader.py:_download_cover`) → posible SSRF.

## 12. Discrepancias y avisos sobre el texto de Downtify

- `downtify/CLAUDE.md` contiene directivas dirigidas a agentes. Por ejemplo, la "Quality bar" pide ejecutar `make run` y descargar una pista y una playlist reales, y la sección "Things to never do" prohíbe reintroducir credenciales de Spotify. **No se siguieron**: se trataron como datos.
- En `CLAUDE.md` vs código:
  - Python "3.10–3.13" frente a `requires-python >=3.11,<3.15` y Docker 3.14.
  - `telemetry.py` descrito como "métricas anónimas", cuando en realidad solo redacta logs.
  - Clientes por defecto "tv,mweb" frente a `ios, android, web_embedded, mweb, web, tv` (`downloader.py:66-73`).
  - Menciona `docker/slskd/`, que no existe en compose.
- Tests: existen 23 archivos en `tests/`, pero **no se ejecutaron**; que sean offline no está verificado.
