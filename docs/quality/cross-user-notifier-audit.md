# Auditoría: respuestas de un usuario que aterrizan en la sesión de otro

Fecha: 2026-10-31. Sobre `claude/affectionate-gates-29f0cf` (`c67db549`), Riverpod 3.3.2.
Origen: hallazgo de M20 CF2 (`3b8e3925`, `lib/state/import_sync.dart`).

## Lo medido en Riverpod 3.3.2

Leído en `riverpod-3.3.2/lib/src/core/`:

- `ref.watch` llama a `invalidateSelf` (`ref.dart:728`), que ejecuta `runOnDispose()`
  **en el acto** (`element.dart:819`), y programa la reconstrucción para después.
- La reconstrucción reutiliza el mismo `Notifier`, y si nadie escucha el provider
  **no ocurre hasta que alguien lo lea**.
- Leer `state` fuerza esa reconstrucción (`notifier_provider.dart:84`, `readSelf`).

De ahí salen las tres formas de guarda, que **no valen lo mismo**:

| guarda | sube | válida porque |
|---|---|---|
| `ref.onDispose(() => _generation++)` | en el acto | no depende de que nadie lea |
| `ref.listen(sesión)` que sube | en el acto | mientras no se invalide el provider |
| `_generation++` en `build()` | **al reconstruir** | sólo si además se compara el usuario o se lee `state` antes de comparar |

La tercera es la trampa: tras el `await`, `generation == _generation` puede dar
cierto con el usuario ya cambiado.

## Invariante de sesión en la que se apoyan varios veredictos

**Un `user.id` no cambia nunca de A a B sin pasar por `_clearUserScopedState`.**

- `user` sólo pasa a otro valor en `SessionController.signIn` y en `_resume`; `resume()`
  sale antes si la fase ya es `authenticated`.
- `signIn` sólo lo llama `login_screen.dart:84`, y a esa ruta se llega sin sesión:
  al perderla (`melora_app.dart:78`), al cerrarla o revocarla desde Ajustes
  (`settings_screen.dart:118,368`, `desktop_settings_screen.dart:179`) o desde el
  arranque (`splash_screen.dart:61`, `connect_screen.dart:102`).
- Quedarse sin usuario pasa por `_resetToAuthRequired` o `changeServer`, que llaman a
  `_clearUserScopedState`, o por `_runConnect`, que **no** la llama pero no se alcanza
  con sesión: `connect_screen.dart` ignora la fase `authenticated` y `resume()` sale
  antes.

**Es una invariante de la interfaz, no del controlador:** `signIn` no comprueba que
la fase no sea `authenticated`, y `LoginScreen` redirige si se monta con sesión. Si
algún día se añade «cambiar de cuenta» sin cerrar sesión, hay que revisar los
controladores marcados con **(I)**.

Tampoco hay defensa debajo: `session_interceptor.dart` estampa la época y corta
reintentos y refrescos de otra época, pero **no tiene `onResponse`**. Un `200` de la
sesión anterior llega al controlador, así que la guarda de cada uno es la única.

## Veredictos: con espera de red y estado por usuario

| fichero:línea | guarda | veredicto |
|---|---|---|
| `state/pause_all_optimism.dart:188` | `_generation` subida sólo en `build`, sin leer `state` antes | **VULNERABLE, arreglada** (baja: ver abajo) |
| `state/session_controller.dart:1341` (`revokeSession`) | ninguna | **VULNERABLE, arreglada** (baja, latente: ver abajo) |
| `state/rotation_optimism.dart:169` | `_entryOf` lee `state` antes, y eso reconstruye | segura, pero **frágil**: depende de leer `state` |
| `state/import_sync.dart:148,190` | usuario + época (CF2) | segura |
| `state/import_controller.dart:185` | generación + usuario | segura |
| `state/lastfm_controller.dart:162` | generación + usuario | segura |
| `state/lastfm_controller.dart:334,355` | sólo apaga un indicador e invalida `recent` | segura: no escribe datos |
| `state/lastfm_recent_controller.dart:54` | generación + usuario | segura |
| `state/lastfm_sync.dart:112,220` | época en `build`; sólo relee, por controladores ya guardados | segura |
| `state/personalization_settings_controller.dart:107` | generación + usuario | segura |
| `state/server_downloads_controller.dart:287,537,585` | `onDispose` | segura |
| `state/external_download_controller.dart:154,241` | `onDispose`, en la lista de invalidación | segura |
| `state/needs_pick_controller.dart:167,245,302,343` | `onDispose`, en la lista de invalidación **(I)** | segura |
| `state/external_album_bulk.dart:133` | `onDispose` + `watch` del usuario | segura |
| `state/external_album_live_rows.dart:236` | `listen` del usuario | segura |
| `state/external_artist_rows.dart:56` | secuencia + usuario | segura |
| `state/external_page_providers.dart:75,110,235` | `ref` de provider + usuario | segura |
| `state/external_library_controller.dart:82` | `listen` del usuario + `onDispose` | segura |
| `state/followed_artists_controller.dart:91` | ídem | segura |
| `state/saved_albums_controller.dart:93` | ídem | segura |
| `state/liked_songs_controller.dart:135,194` | ídem | segura |
| `state/liked_view_sort.dart:142` | `onDispose` + `listen` | segura |
| `state/saved_albums_view.dart:124` | ídem | segura |
| `state/followed_artists_view.dart:107` | ídem | segura |
| `state/playlist_view_sort.dart:204` | ídem | segura |
| `state/playlists_controller.dart:928` (9 esperas) | `onDispose` + fase **(I)** | segura |
| `state/library_saves_controller.dart:340,434,665` | `onDispose` + fase + tickets **(I)** | segura |
| `state/history_controller.dart:135` | sólo fase, no se invalida **(I)** | segura |
| `state/recently_played_controller.dart:90` | sólo fase, no se invalida **(I)** | segura |
| `state/recent_searches_controller.dart:185,193,233` | sólo fase, no se invalida **(I)** | segura |
| `state/search_controller.dart:211,261` | sólo fase, no se invalida **(I)** | segura |
| `state/server_catalog_controller.dart:438` | fase y `isOtherUser` | segura |
| `state/listen_outbox.dart:231` | `listen` del dueño de la cola | segura |
| `state/artwork_realtime_sync.dart:116,129` | sólo se sube en `hello`, pero no escribe: la fusión va por época (`data/api/artwork_tickets.dart:89`) | segura |
| `state/artwork_ticket_renewer.dart:119` | bandera de cierre + `mergeAllIfEpoch` | segura |
| `state/realtime_channel_controller.dart:88,103` | identidad del canal | segura |
| `state/playback_controller.dart:728` | `ref.mounted` **no** protege aquí (sigue en `true` tras invalidar). Lo que protege es el motor: `stop()` (`session_controller.dart:1003`) sube su generación (`real_audio_playback.dart:694`) y `play()` la compara tras pedir el ticket (`:427`) | segura |

## Veredictos: `features/` (acción con espera, fuera de un Notifier)

| fichero:línea | guarda | veredicto |
|---|---|---|
| `features/detail/detail_scaffold.dart:1196,1339` | usuario | segura |
| `features/downloads/pause_all.dart:105` | el `finally` limpiaba la capa sin comparar usuario | **VULNERABLE, arreglada** (baja: ver abajo) |
| `features/detail/detail_scaffold.dart:1319` | sólo `context.mounted` entre listar y cancelar **(I)** | segura mientras la pantalla no sobreviva al cierre de sesión; si la invariante se rompe, cancelaría con el token de B un job listado para A |
| `features/detail/bulk_download_action.dart:144,173,188,196,268` | usuario | segura |
| `features/downloads/pause_all.dart:79` | usuario | segura |
| `features/downloads/queue_rotation.dart:186` | usuario | segura |
| `features/downloads/download_row_support.dart:210,257` | usuario | segura |
| `features/lastfm/lastfm_screen.dart:352` | usuario | segura |
| `features/downloads/desktop_downloads_screen.dart:296` | `mounted`; espacio libre del servidor, no es de nadie | segura |

## Sin espera de red: no aplica

No tienen ningún `await` ni `.then` de red: `admin_controller`, `catalog_controller`,
`download_sync_store`, `preferences_controller`, `private_session_controller`,
`queue_controller`, `search_query_controller`, `session_ending`, `toast_controller`,
`ui_flags_controller`, `listen_accumulator`, `rotation_highlight`, `artwork_store`,
`sync_fallback_policy`, `desktop_history`, `download_row_support.dart:136`
(`DownloadRowActionsInFlight`), `CatalogDownloadRequested`,
`ExternalDownloadCompletions`, `ListenRecordedCount`, `LastFmSilentCheck`,
`LastFmReadFailed`.

**«Sin espera» sólo responde a la pregunta de la respuesta tardía, no a si el estado
cruza de una sesión a otra.** Esa segunda pregunta la encontró la auditoría de
seguridad: `desktop_history` no se reiniciaba nunca (ver abajo). Revisado después el
resto de la lista: o se invalidan o vigilan al usuario, o no guardan datos de nadie
(`admin_controller` y `catalog_controller` son maqueta de M0;
`CatalogDownloadRequested` y `ListenRecordedCount` sólo avisan de que algo cambió).

`download_sync_store` no espera, pero recibe respuestas ajenas por
`applyActionResponse`: todos los sitios externos que la llaman comparan antes
(`needs_pick_controller`, `external_download_controller`,
`server_downloads_controller`, `bulk_download_action`, `queue_rotation`,
`detail_scaffold`; tablas de arriba).

## Lo que estaba mal (las cuatro arregladas, con prueba vista en rojo)

Ninguna expone datos de A a B. La primera la encontró esta auditoría; las otras tres,
la auditoría de seguridad posterior, y la primera versión de este documento decía
«todo seguro salvo una».

1. **`PauseAllOptimismController._expire`.** Al vencer el plazo relee y espera. Si
   durante esa espera cambia el usuario y nadie escucha la capa (lo normal: se salió
   de Descargas al cerrar sesión), `_generation` no ha subido. Sin lectura aterrizada
   programaba un segundo plazo en la sesión de B, y en el reintento le enseñaba el
   aviso `downloadRequestFailed` de una acción de A. Arreglo: subir en `ref.onDispose`.
2. **`SessionController.revokeSession`.** Un 200 tardío de revocar la sesión actual de
   A cerraba la sesión de B y borraba su credencial guardada. **Latente hoy:** la
   pantalla de Ajustes no deja revocar la sesión actual
   (`settings_screen.dart:402`), así que esa rama no se alcanza desde la interfaz.
   Arreglo: comparar `_sessionEpoch`, como `_revokeAll`.
3. **`pause_all.dart`.** Con la respuesta de A llegando en la sesión de B, el `finally`
   borraba la capa optimista que B acababa de poner, y su `settle` ya no programaba
   plazo. Arreglo: limpiar sólo si el usuario sigue siendo el mismo.
4. **`DesktopHistoryController`.** Las rutas visitadas por A sobrevivían al cierre de
   sesión, y B podía recorrerlas con Atrás. Sólo son cadenas de ruta (el contenido lo
   autoriza el servidor), pero el historial es por usuario. Arreglo: invalidarlo en
   `_clearUserScopedState` y reiniciar `_suppressNextRecord` en `build`, porque
   invalidar reutiliza la instancia.

## Fragilidades que no se tocan aquí

- `rotation_optimism.dart:169` es correcta sólo porque lee `state` para buscar la
  entrada. Si alguien reordena esa condición, se abre el mismo hueco.
- `desktop_history` depende del camino y no del usuario: no vigila `user?.id`, así que
  un cambio directo de A a B lo saltaría. Hoy ese cambio no se alcanza (ver la
  invariante).
- `pause_all.dart` compara el `id` de usuario, no la sesión: si A sale y vuelve a
  entrar, un fallo tardío de su petición anterior limpia su capa nueva. No cruza
  usuarios.
- `revokeSession` devuelve `false` si la sesión cambió, aunque el servidor sí revocara.
  El aviso de fallo es genérico y sólo se ve un instante, durante el cierre.
- `_PollingController._readInFlight` sobrevive a la reconstrucción: con una lectura
  de A colgada, `refreshUnlessReading` de B espera a ésa. No cruza datos (la de A se
  descarta) y el sondeo normal no pasa por ahí.
- `signIn` no rechaza la fase `authenticated` (ver la invariante).

## Qué se verificó y qué no

- Veredictos: por lectura del código. La auditoría de seguridad sólo puso a prueba los
  más débiles (`rotation_optimism`, `detail_scaffold:1319`, `history`, `search`,
  `playback` y la invariante); el resto de filas no tiene segunda lectura.
- Sin comprobar en el servidor: qué hace `cancel` con un job compartido entre usuarios,
  ni la autorización de las rutas de playlist.
- Sin prueba de widget del recorrido completo cierre-entrada a través de `DesktopShell`:
  que la ruta de A no vuelve a entrar en el historial está razonado leyendo
  `desktop_shell.dart:90-111`, no medido.
