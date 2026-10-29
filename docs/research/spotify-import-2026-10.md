# Importar playlists de Spotify — investigación de estado (M20)

> **Fecha de consulta de todas las fuentes: 2026-10-28.** Investigación de sólo lectura: ninguna credencial,
> ninguna llamada a `api-partner.spotify.com`, ningún código copiado (D-01).
> Parte de `docs/specifications/integrations/spotify-import.md` (verificada 2026-09-12) y **no la repite**:
> sólo dice qué ha cambiado, qué se confirma y qué sigue abierto.
>
> Marcas: **[oficial]** documentación de Spotify / Apple / Google · **[tercero]** repos, issues, prensa, webs de
> proveedores · **[no verificado]** no confirmado por ninguna fuente directa.

---

## 1. ¿Sigue valiendo el mecanismo de D-40 hoy?

**Respuesta corta: probablemente sí, con evidencia indirecta; no hay confirmación directa del token.**

| # | Hallazgo | Marca |
|---|---|---|
| 1.1 | **GET de sólo lectura hecho** a `open.spotify.com/embed/playlist/37i9dQZF1DXcBWIGoYBM5M` («Today's Top Hits»): responde, título «Today's Top Hits», autor «Spotify», **50 filas** visibles. La herramienta de fetch entrega el texto renderizado y **elimina los `<script>`**, así que **no se pudo ver `__NEXT_DATA__` ni comprobar el token**. Las 50 filas **no discriminan** el tope del embed (esa playlist ronda las 50). | observación propia; `__NEXT_DATA__`/token **[no verificado]** |
| 1.2 | Downtify upstream, `downtify/spotify.py` en `main` (último commit al fichero 2026-09-27): sigue usando `pathfinder/v1/query`, `operationName=fetchPlaylist` y **el mismo `sha256Hash` `a65e1219…cb4`** que el clon local read-only (`downtify/downtify/spotify.py:541-543`). El hash **no rotó** entre el 2026-09-12 y, al menos, el 2026-09-27. Sin cabecera `client-token`, sin TOTP; token sacado de `__NEXT_DATA__`; `app-platform: WebPlayer`; páginas de 100, 4 en paralelo (commit 34d63a3 del 2026-09-14 «parallelize … Spotify paging»). | **[tercero]** [raw](https://raw.githubusercontent.com/henriquesebastiao/downtify/main/downtify/spotify.py), [commits](https://github.com/henriquesebastiao/downtify/commits/main/downtify/spotify.py) |
| 1.3 | Downtify upstream ahora **cachea el token anónimo hasta su caducidad declarada** (respaldo 300 s). Implica que el payload trae un campo de caducidad; el nombre del campo **no se ha comprobado** (el clon local no tiene esa lógica). Matiza §1.3 de la spec. | **[tercero]**; nombre del campo **[no verificado]** |
| 1.4 | Tracker de issues de Downtify hasta 2026-10-27: **ningún** título sobre fallo de lectura de playlist, `PersistedQueryNotFound`, 401/403/429 o embed. Ausencia de evidencia, no prueba. | **[tercero]** [issues](https://github.com/henriquesebastiao/downtify/issues?q=is%3Aissue+spotify) |
| 1.5 | **Otra vía distinta, la que ha roto:** `open.spotify.com/api/token` del web player exige **TOTP con secretos que rotan** (librespot wiki; SpotifyPlus #94; spotify-monitor dice «caducan cada dos días»). SpotAPI (base de `spotipyFree`, que spotDL usa por defecto en su rama dev) depende de un host de secretos (`code.thetadev.de`) que **desapareció en mayo de 2026** (#72), más «tls errors» (#73) y «Could not get session auth tokens» intermitente (#66). **No afecta al camino de D-40** (token del embed), pero es donde está el resto del ecosistema y sería el «plan B» si el embed dejara de traer el token: más frágil. | **[tercero]** [SpotAPI #72](https://github.com/Aran404/SpotAPI/issues/72), [#66](https://github.com/Aran404/SpotAPI/issues/66), [issues](https://github.com/Aran404/SpotAPI/issues), [librespot wiki](https://github-wiki-see.page/m/librespot-org/librespot/wiki/Reverse-engineering), [SpotifyPlus #94](https://github.com/thlucas1/homeassistantcomponent_spotifyplus/issues/94), [spotify-monitor](https://pypi.org/project/spotify-monitor/2.6/), [spotipyFree](https://pypi.org/project/spotipyFree/) |
| 1.6 | spotDL: PR #2631 (2026-03-20, draft desde 2026-05-13) por 403 en `/playlists/{id}/tracks` en modo desarrollo; el mantenedor indica que spotDL **sustituyó `spotipy` por `spotipyfree`** por defecto. Es decir: spotDL abandona la Web API oficial por la vía no oficial. | **[tercero]** [PR #2631](https://github.com/spotDL/spotify-downloader/pull/2631) |
| 1.7 | Cambio del nombre de la operación, `pathfinder/v2`, bloqueo por IP o por huella TLS **en el camino del embed**: **sin evidencia en ningún sentido**. Un gist usa `fetchPlaylistMetadata` en v1 (otra operación, no sustituye a `fetchPlaylist`). | **[no verificado]**; [gist](https://gist.github.com/BitesizedLion/9fd34f8ab6393cd1a858c7ba2578284c) **[tercero]** |
| 1.8 | **Riesgo legal nuevo:** el 2026-10-20 el desarrollador de SpotiFLAC retiró los repos públicos de SpotiFLAC y SpotiFLAC Next tras una notificación de los representantes legales de Spotify. SpotiFLAC **sólo leía metadatos de Spotify** y descargaba de otros servicios —el mismo perfil que Melora—. Motivo exacto no publicado. **Actualiza R5 / el «riesgo aceptado» de D-40; no lo re-decide.** | **[tercero]** [Android Authority](https://androidauthority.com/spotify-spotiflac-legal-notice-takedown-3725957) (403 al fetch; contenido vía buscador), [Smartworld](https://www.smartworld.it/news/spotiflac-diffida-spotify-repository-github-rimossi.html) |

**Acción que sigue siendo obligatoria antes de implementar** (spec §2.1): una prueba empírica controlada que
confirme token en `__NEXT_DATA__`, campo de caducidad, `description` y `ownerV2` en `playlistV2`. Esta
investigación no la sustituye.

---

## 2. API oficial (Spotify Web API) — estado a 2026-10-28

| # | Hecho | Marca |
|---|---|---|
| 2.1 | Cambios del 2024-11-27, punto 8 literal: **«Algorithmic and Spotify-owned editorial playlists»** restringidas para apps nuevas y apps en modo desarrollo sin solicitud de extensión pendiente. **Cierra el [NO VERIFICADO] de la spec §8.** | **[oficial]** [blog 2024-11-27](https://developer.spotify.com/blog/2024-11-27-changes-to-the-web-api) |
| 2.2 | En la práctica esas playlists devuelven **404** en `Get Playlist`/`Get Playlist Items` para clientes sin cuota extendida (incluidos charts globales). | **[tercero]** [foro](https://community.spotify.com/t5/Spotify-for-Developers/404-Resource-not-found-for-Playlists-by-Spotify/td-p/6552598) |
| 2.3 | Febrero 2026: apps nuevas en modo desarrollo desde **2026-02-11**; existentes migradas el **2026-03-09**. Dueño con **Premium** obligatorio (si caduca, la app deja de funcionar); **5 usuarios** por app (lista blanca). | **[oficial]** [guía de migración](https://developer.spotify.com/documentation/web-api/tutorials/february-2026-migration-guide), [blog 2026-02-06](https://developer.spotify.com/blog/2026-02-06-update-on-developer-access-and-platform-security), [quota modes](https://developer.spotify.com/documentation/web-api/concepts/quota-modes) |
| 2.4 | `/playlists/{id}/tracks` → **`/playlists/{id}/items`**. `GET /playlists/{id}/items`: **sólo playlists que el usuario posee o en las que colabora; si no, 403**. En `GET /playlists/{id}` el contenido (`items`) sólo viene para esas; del resto, sólo metadatos. Máx. **50** por página. Campo `track` deprecado → `item`. | **[oficial]** [guía](https://developer.spotify.com/documentation/web-api/tutorials/february-2026-migration-guide), [Get Playlist Items](https://developer.spotify.com/documentation/web-api/reference/get-playlists-items) |
| 2.5 | Eliminados en modo desarrollo: `GET /users/{id}/playlists`, `GET /tracks` (multi), `GET /browse/*`, etc. `external_ids` (ISRC) de pista y álbum **se mantiene** (revertido en marzo 2026). | **[oficial]** [guía](https://developer.spotify.com/documentation/web-api/tutorials/february-2026-migration-guide), [changelog marzo 2026](https://developer.spotify.com/documentation/web-api/references/changes/march-2026) |
| 2.6 | El 2026-03-09 Spotify **aplazó** el recorte de endpoints para integraciones existentes; Premium/5 usuarios/1 Client ID sí entraron. Una app **nueva** de Melora estaría bajo el régimen completo. | **[oficial]** [blog 2026-02-06 (actualización)](https://developer.spotify.com/blog/2026-02-06-update-on-developer-access-and-platform-security) |
| 2.7 | Cuota extendida: **sólo organizaciones** (desde 2025-05-15), **≥ 250k MAU**, entidad legal, servicio lanzado. Inalcanzable para un self-hosted personal. | **[oficial]** [quota modes](https://developer.spotify.com/documentation/web-api/concepts/quota-modes) |
| 2.8 | Client IDs por desarrollador subidos a 25 en julio 2026 (lo dice la guía oficial); caducidad de refresh tokens a 6 meses desde 2026-07-20 (sólo por fragmentos de búsqueda). | 25 IDs **[oficial]**; refresh 6 meses **[tercero]** [SyncLyrics](https://newreleases.io/project/github/AnshulJ999/SyncLyrics/release/v2.3.0) |

**Conclusión para la spec §8 / pregunta 3:** para una instancia self-hosted, la vía oficial sólo sirve para que
cada usuario importe **sus propias playlists (o colaborativas) y sus «Canciones que te gustan»**, iniciando
sesión, con como mucho 5 usuarios por instancia y el admin con Premium. **No puede importar un enlace pegado de una
playlist editorial ni de otro usuario.** Ya no es una alternativa general al importador; sería, como mucho, un
complemento para «mis playlists».

---

## 3. Qué se puede importar por cada vía

| Tipo | Scraper (D-40) | Web API oficial (modo desarrollo) |
|---|---|---|
| Pública de usuario | Sí (es el caso base) **[tercero]** | **No** salvo que sea tuya o colaboras (403) **[oficial]** |
| Editorial de Spotify (`37i9dQZF1D…`) | Sí, el embed respondió (1.1) | No (2.1, 2.2) **[oficial]/[tercero]** |
| Algorítmica / personalizada (Daily Mix, mixes de ánimo, Discover Weekly) | **Devuelve la versión genérica anónima, no la del usuario**: issue Downtify #489 (2026-10-25) compara el «Sad Mix» `37i9dQZF1EVKuMoAJjoTIw` logueado vs. incógnito y salen listas distintas. Hipótesis del reportero, sin diagnóstico del mantenedor. **Importaría contenido equivocado sin error.** | No (2.1) **[oficial]** |
| Privada | No (embed sin acceso; spec §3 `NOT_FOUND`) | Sí, si es tuya, con `playlist-read-private` **[oficial]** |
| «Canciones que te gustan» | No: no tiene URL pública | Sólo con login (`/me/tracks`) — no verificado en la lista de endpoints conservados **[no verificado]** |
| Ficheros locales en la playlist | **[no verificado]** | Vienen con `is_local: true` **[oficial]** |
| Episodios de podcast | **[no verificado]** | Sólo con `additional_types=episode`; `item` puede ser episodio **[oficial]** |

Fuentes de la tabla: [Downtify #489](https://github.com/henriquesebastiao/downtify/issues/489) **[tercero]**, [Get Playlist Items](https://developer.spotify.com/documentation/web-api/reference/get-playlists-items) **[oficial]**.

**Tope del embed (sólo relevante si falla GraphQL):** las fuentes discrepan — 50 (actor de Apify), ~50-100
(Downtify), 100 (SpotifyScraper), 200 (respuesta de personal de Spotify, sin fecha). No se elige cifra.
**[tercero]** [foro Spotify](https://community.spotify.com/t5/Spotify-for-Developers/Spotify-Playlists-Limited-To-100-Tracks-When-Embedded/td-p/5246863), [SpotifyScraper FAQ](https://spotifyscraper.readthedocs.io/en/latest/faq/).

---

## 4. Cómo lo hacen las apps de transferencia

### 4.1 Estructura (consistente entre fuentes → apta para decidir)

| Rasgo | Evidencia |
|---|---|
| **Inicio de sesión en el servicio origen**, no pegar enlace (Apple, YouTube Music, Soundiiz, FreeYourMusic). Excepción: **TuneMyMusic** acepta además pegar una URL de playlist, texto libre o fichero. | Apple **[oficial]**, Google **[oficial]**, TuneMyMusic home **[tercero]** |
| **Proceso en segundo plano**; no hace falta tener la app abierta; al acabar aparecen las playlists en la biblioteca. | Google **[oficial]**; Apple: espera y luego estado final **[oficial]** |
| **No encontradas → lista aparte revisable.** Apple: revisión de no coincidentes con versiones alternativas. TuneMyMusic: lista al final, filtro «sólo las que faltan», descarga CSV. FreeYourMusic: puntuación de confianza por coincidencia y botón de re-buscar. Soundiiz: notificación de no coincidentes, histórico 7 días. | Apple **[oficial]**; resto **[tercero]** |
| **Sin sincronización posterior** en las transferencias oficiales: Google lo dice expresamente; Apple no lo ofrece. La sincronización automática existe sólo como **función de pago** de terceros (Soundiiz 20 sync, 1 en gratis; TuneMyMusic hasta 20). | Google **[oficial]**; Soundiiz/TuneMyMusic **[tercero]** |
| **Sólo playlists creadas por el usuario**: «Playlists created by the music service won't transfer» (Apple). Las «Me gusta» van a Favoritos. | Apple **[oficial]** |
| Lo hace **un tercero** en ambos casos oficiales (Apple: SongShift según prensa; Google: TuneMyMusic/Soundiiz). Google: podcasts no soportados. | Apple/Google **[oficial]**; SongShift **[tercero]** |
| Hay casos de **versión sustituida sin aviso** (remix/reedición) que el informe de faltantes no recoge. | **[tercero]** [playlistgo](https://www.playlistgo.io/reviews/tunemymusic-review/) |

### 4.2 Etiquetas y límites (proponer, no decidir; pueden cambiar)

- Apple: «Transfer Complete», «Some Music Needs Review», **30 días** para revisar, no se puede iniciar otra transferencia mientras haya pendientes **[oficial]**.
- Soundiiz gratis: elegir **hasta 200 pistas** de una playlist de cualquier tamaño, una playlist cada vez **[tercero, web del proveedor]**.
- TuneMyMusic gratis: **500 pistas** en total y exportar a TXT/CSV **[tercero, web del proveedor]**.
- FreeYourMusic: límites del plan gratis no encontrados **[no verificado]**.

Fuentes: [Apple 118249](https://support.apple.com/118249), [YouTube Music 14729358](https://support.google.com/youtubemusic/answer/14729358?hl=en), [Soundiiz pricing](https://soundiiz.com/pricing), [TuneMyMusic help](https://www.tunemymusic.com/help), [FreeYourMusic primera transferencia](https://freeyourmusic.com/help/getting-started/your-first-transfer).

---

## 5. Preguntas de producto que salen de aquí

1. **Mixes personalizados** (`37i9dQZF1E…`): ¿rechazar, avisar («importarás la versión pública, no la tuya») o importar sin más? El scraper no puede dar la versión del usuario.
2. **Riesgo legal (1.8):** ¿se mantiene D-40 tal cual tras SpotiFLAC, o se limita (p. ej. instancia privada, sin exponer importación a terceros)?
3. **Vía oficial**: dado §2, ¿se descarta definitivamente o se plantea sólo para «mis playlists / Canciones que te gustan» con login (≤ 5 usuarios, admin con Premium)?
4. **No encontradas**: ¿lista aparte revisable tipo Apple/TuneMyMusic? ¿con plazo?
5. **Sincronización**: D-31 ya dice «Volver a sincronizar» manual, alineado con Apple/Google (sin sync automática).
6. **Locales y episodios**: comportamiento del scraper sin verificar; decidir si se omiten con aviso.

## 6. Sonda empírica (spec §2.1), 2026-10-28

Ejecutada **por el owner** en su máquina (el clasificador de permisos de la sesión bloqueó la llamada desde el agente),
con `scratchpad/probe_spotify.py`: dos playlists editoriales públicas, sólo lecturas; se imprimen recuentos y nombres
de claves, nunca el token. **Medido:**

| Qué | Today's Top Hits (`37i9dQZF1DXcBWIGoYBM5M`) | All Out 80s (`37i9dQZF1DX4UtSsGT1Sbe`) |
|---|---|---|
| Embed `open.spotify.com/embed/playlist/<id>` | 200, `__NEXT_DATA__` presente | 200, igual |
| Ruta de la entidad | `props.pageProps.state.data.entity` (la primera de las tres) | igual |
| Filas en el embed | 50 (la playlist tiene 50) | **100 de 150**: el embed corta en **100** |
| Claves de una fila del embed | `audioPreview, contentRatings, duration, entityType, isExplicit, isNineteenPlus, isPlayable, playabilityReason, subtitle, title, uid, uri` (sin lista de artistas ni álbum) | igual |
| Token anónimo | presente; `session` = `accessToken`, **`accessTokenExpirationTimestampMs`**, `isAnonymous` | igual |
| `pathfinder` `fetchPlaylist`, hash `a65e1219…` | **200** | **200** |
| `playlistV2` | `name`, **`description`**, **`ownerV2`**, `images`, `revisionId`, `content`, … | igual |
| `content.totalCount` / ítems en la página | 50 / 50 | 150 / 100 (pagina de 100) |
| Ítem | `addedAt, addedBy, attributes, itemV2, itemV3, uid`; `itemV2.data.__typename = Track` con **`artists`, `albumOfTrack`, `trackDuration`, `discNumber`, `trackNumber`, `uri`** | igual |
| Locales / episodios | 0 / 0 (no medible con estas playlists) | 0 / 0 |

**Conclusiones:**
1. El mecanismo de D-40 **funciona hoy** tal como lo describe la spec de 2026-09-12: misma ruta, mismo hash, sin
   `client-token`.
2. El tope del embed es **100**: el *fallback* sólo vale para playlists de ≤ 100 y, por D-283.5, una lectura más larga
   que falle en `pathfinder` falla entera.
3. El token trae su **caducidad** (`accessTokenExpirationTimestampMs`): se puede respetar sin adivinarla. Nunca se
   persiste.
4. `pathfinder` da **artistas, álbum y duración por pista**; el embed sólo `subtitle`. Para el *matching* la fuente es
   `pathfinder`.
5. **Sin verificar:** cómo vienen las pistas locales y los episodios (`__typename` distinto de `Track`, o `uri`
   `spotify:local:` / `spotify:episode:`). La spec debe detectarlos por ambos y probarlo con datos grabados.

---

## 7. Grabaciones reales (F0), 2026-10-29

El owner ejecutó `tools/record_spotify_fixtures.py`; las grabaciones saneadas (sin token ni datos de cuenta)
están en `MeloraServer/tests/fixtures/spotify/` y las prueba `tests/unit/test_spotify_import_recorded.py`
(sin red). Qué pasó de **supuesto** a **medido**:

- **Álbum** (Back In Black): `entity.type = "album"`, `name`, artista en `subtitle` ("AC/DC"), **sin** `authors`, y `trackList` presente.
- **Canción**: `entity.type = "track"`, `name`, `artists[].name`, `duration` en ms.
- **Páginas de `pathfinder`**: confirmada la forma de §6 (`itemV2.data.__typename = "Track"`, `artists.items[].profile.name`, `albumOfTrack.name`, `trackDuration.totalMilliseconds`, `contentRating.label`). Playlist de 150 = 2 páginas (100 + 50); el embed de esa playlist se corta en 100.
- El proveedor lee las tres playlists/entidades grabadas sin cambios de código.

**Sigue SIN medir:** pistas locales y episodios. Ninguna playlist grabada los tenía, así que su forma
(`spotify:local:`/`spotify:episode:`, `LocalTrack`/`Episode`) sigue siendo supuesto, igual que el cuerpo de un
hash caducado.
