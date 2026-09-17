# M0 — Arquitectura de MeloraClient (UI completa con mocks)

Fecha: 2026-09-16 · Estado: **normativo para M0** · Milestone: M0 · `UI_GATE = PENDING`

Este documento es el contrato único que siguen todos los agentes que escriben código de `MeloraClient/`
durante M0. Deriva de `docs/discovery/ui-map.md`, `docs/discovery/mobile-desktop-differences.md`,
`docs/discovery/feature-matrix.md`, las decisiones `D-01`…`D-95` de `docs/discovery/open-questions.md`
y `docs/implementation-plan.md` §4.

**Nadie debe releer los prototipos HTML completos para implementar una pantalla.** Si falta un dato,
se consulta `ui-map.md` por el `M:Lx` / `D:Lx` correspondiente y se lee solo ese rango.

---

## 1. Reglas de alcance de M0 (vinculantes)

1. **Sin backend, sin red, sin reproducción real.** Ninguna llamada HTTP, ningún socket, ningún
   `audioplayers`/`just_audio`. Todo sale de fixtures deterministas en memoria.
2. **Determinismo.** Los mismos datos, en el mismo orden, en cada arranque. Nada de `Random()` sin
   semilla, nada de `DateTime.now()` en los fixtures. Las fechas del mock son constantes.
3. **El progreso simulado está permitido y es visible.** Una descarga simulada avanza con un `Ticker`
   determinista para poder ver `DOWNLOADING` con porcentaje, MB/s y ETA. Esto **no** es "simular que
   la feature funciona": es la única forma de enseñar el estado visual, y el paquete de pruebas del
   owner lo declara explícitamente como simulación.
4. **Controles de features que aún no existen** (`implementation-plan.md` §8): se muestran **visibles
   y deshabilitados**, con el estado visual de deshabilitado de la UI aprobada, y con `tooltip` o
   texto de apoyo que explique que llegará en un milestone posterior. **Nunca** un control que
   parezca operativo y no haga nada. En M0 esto no aplica a casi nada, porque M0 **es** la UI: todas
   las pantallas navegan y todos los estados se pueden alcanzar. Aplica solo a lo listado en §9.3.
5. **Nada de features descartadas.** Lo eliminado por decisión (`D-04`, `D-12`, `D-16`, `D-32`,
   `D-37`, `D-46`) no se implementa ni se deja como control muerto. Lista exacta en §9.4.
6. **Sin secretos.** Ningún token, contraseña ni credencial real, ni siquiera de mentira con aspecto
   real. Las contraseñas del mock se validan contra una constante evidente y documentada.
7. **`flutter analyze` sin errores ni warnings** es condición de entrega de cada bloque.

---

## 2. Stack y versiones

| Elemento | Versión | Por qué |
|---|---|---|
| Flutter | 3.41.7 stable · Dart 3.11.5 | Toolchain instalada y verificada (`flutter doctor` sin incidencias) |
| `flutter_riverpod` | `^3.3.2` | Estado reactivo con **invalidación selectiva**, que es literalmente lo que exige `D-15` |
| `go_router` | `^17.5.0` | Pilas por pestaña (`StatefulShellRoute`), historial de navegador en desktop y **deep links desde el principio** (`D-17`) |
| `mocktail` | `^1.0.5` (dev) | Dobles en tests sin codegen |

**Sin codegen.** Ni `build_runner`, ni `freezed`, ni `riverpod_generator`, ni `json_serializable`.
Modelos escritos a mano con `const` constructor, `copyWith` y `==`/`hashCode` explícitos.
Motivo: `.claude/rules/code-style.md` ("prefer the simplest implementation", "no abstracciones
especulativas") y M0 no serializa nada.

**Notas de API que hay que respetar (Riverpod 3, no 2):**
- `Ref` ya **no** es genérico: se escribe `Ref ref`, nunca `Ref<Something> ref`.
- `Notifier`/`AsyncNotifier` con `NotifierProvider`; **no** usar `StateProvider` ni
  `StateNotifierProvider` (legacy en 3.x).
- `ProviderScope` en la raíz; `ref.invalidate(...)` es el mecanismo oficial de refresco de `D-15`.

**Tipografía.** El diseño usa Plus Jakarta Sans 400-800. En M0 se define un único
`AppTypography` con los tamaños, pesos y `letterSpacing` del diseño y `fontFamily` centralizado en
**una sola constante**. Mientras no esté aprobado incorporar el fichero de fuente (SIL OFL) al
repositorio, esa constante es `null` y se usa la fuente del sistema. Cambiarla por el nombre de la
familia empaquetada es una línea. **Ningún widget declara `fontFamily` por su cuenta.**

---

## 3. Estructura de carpetas

```
MeloraClient/
  lib/
    main.dart                      # runApp(ProviderScope(child: MeloraApp()))
    app/
      melora_app.dart              # MaterialApp.router + tema
      layout_resolver.dart         # D-22: elige shell en UN solo punto
      routing/
        routes.dart                # nombres y paths de ruta (constantes)
        mobile_router.dart         # StatefulShellRoute: 5 pestañas con pila propia
        desktop_router.dart        # historial global tipo navegador
      theme/
        app_colors.dart            # tokens de color (ui-map §4)
        app_typography.dart
        app_spacing.dart           # radios, espaciados, duraciones
        app_gradients.dart
        melora_theme.dart          # ThemeData mobile / desktop
    domain/                        # modelos puros, sin Flutter
      track.dart                   # Track, Availability, PlaybackState, DownloadProgress
      track_list.dart              # TrackListItem, TrackList, TrackListDownloadSummary
      album.dart  artist.dart  playlist.dart  mix.dart
      artwork.dart
      library.dart                 # LibraryItemRef, BrowseTile, HistoryEntry, RecentlyAddedEntry
      user.dart                    # User, Role, Permission
      session.dart                 # Session, ServerInfo, ConnectionSecurity
      download.dart                # DownloadRequest, BulkDownloadRequest, MatchCandidate
      lastfm.dart                  # LastFmStatus, PersonalizationReadiness, Scrobble
      spotify_import.dart          # SpotifyImportPreview, SpotifyImportSummary
      admin.dart                   # ManagedUser, Invitation, StorageStats, ProviderStatus
    mock/
      mock_catalog.dart            # catálogo determinista (§7)
      mock_users.dart  mock_admin.dart  mock_lastfm.dart
      mock_clock.dart              # reloj fijo para que el mock sea determinista
    state/                         # providers Riverpod; NADA de widgets aquí
      session_controller.dart
      catalog_controller.dart
      library_controller.dart
      playback_controller.dart
      queue_controller.dart
      downloads_controller.dart
      lastfm_controller.dart
      admin_controller.dart
      import_controller.dart
      toast_controller.dart
      ui_flags_controller.dart     # estados forzados para probar loading/error/permisos
    ui/                            # widgets compartidos, sin lógica de negocio
      artwork_image.dart           # D-41: carátula con fallback de iniciales
      track_row.dart               # presentación compacta (móvil)
      track_table_row.dart         # presentación tabular (desktop)
      state_chip.dart  download_bar.dart  equalizer_bars.dart
      album_card.dart  artist_card.dart  mix_card.dart  playlist_card.dart
      section_header.dart  filter_chips.dart  settings_group.dart  melora_toggle.dart
      empty_state.dart  error_state.dart  loading_state.dart  restricted_state.dart
      primary_button.dart  ghost_button.dart  destructive_button.dart
      melora_toast.dart  hero_header.dart
    features/
      onboarding/    home/    search/    library/    detail/    downloads/
      player/    queue/    playlists/    settings/    admin/    lastfm/
      spotify_import/    profile/
  test/
    domain/    state/    widget/    navigation/
  assets/
    images/      # placeholder genérico de Melora y artwork mock generado localmente
```

Regla de dependencias, en un solo sentido:
`features/ → state/ → domain/` y `features/ → ui/ → domain/`.
`domain/` **no importa Flutter**. `state/` no importa `features/`. `ui/` no importa `state/`
salvo widgets explícitamente declarados como "conectados" (`track_row.dart` recibe datos por
parámetro, no los busca).

Dentro de `features/<x>/` se admite `mobile/`, `desktop/` y `shared/` cuando las dos plataformas
divergen de verdad. Si la pantalla es igual en ambas, no se duplica.

---

## 4. Tokens visuales

Tomados de `ui-map.md` §4. Se declaran **una sola vez** en `app/theme/` y nadie escribe un color
literal fuera de ahí.

```
Fondos     page #07080F · app #0A0B14 · desktopChrome #0C0E1A
           surface #131524 · surfaceRaised #1C1F33 · surfaceSunken #0F111E
Texto      primary #F3F4FA · strong #E6E8F2 · secondary #B7BBD0
           muted #8E93AE · faint #6F748F · disabled #4E5372
Acentos    blue #2E7BFF / #7FB0FF · violet #8B3DFF / #C08BFF
           pink #FF2D87 / #FF7FB8 · cyan #00C2FF
Semántica  success #35D6A4 · warning #FFB238 / #FFC46B
           error #FF4D5E / #FF8A95 / #FF6B7A
Degradados primaryMobile  #2E7BFF → #8B3DFF → #FF2D87
           primaryDesktop #00C2FF → #8B3DFF → #FF2D87
Radios     pill 99 · card 16-22 (móvil) / 12-16 (desktop) · row 14 (móvil) / 10-11 (desktop)
Animación  eq (ecualizador) · rise (entrada) · glow (barras del splash)
```

La divergencia del degradado primario entre móvil y desktop está **observada y es intencionada**:
`AppGradients.primary(context)` la resuelve por shell. No se unifica sin decisión del owner.

Mapa de color por estado de pista, único para toda la app:

| Estado | Color | Etiqueta móvil | Etiqueta desktop |
|---|---|---|---|
| `available` | `success` | `On your server` | `On server` |
| `downloading` | `cyan` | `Downloading` | `Downloading` |
| `queued` | `warning` | `Queued` | `Queued` |
| `matching` | `violet` | `Matching…` | `Matching…` |
| `needsPick` | `warning` | `Needs your pick` | `Needs your pick` |
| `failed` | `error` | `Failed` | `Failed` |
| `notAvailable` | `muted` | `Not on your server` | `Not on server` |

---

## 5. Modelo de dominio

Traducción literal de `D-82` y `D-83`. **Los estados de descarga y de reproducción son dos ejes
independientes, y la disponibilidad global es un tercer eje independiente de la biblioteca privada.**

```dart
enum Availability { notAvailable, matching, needsPick, queued, downloading, available, failed }
enum PlaybackState { idle, loading, playing, paused, error }
```

- `Availability.failed` y `Availability.needsPick` **no se mezclan nunca**. `failed` ofrece
  **Try again**; `needsPick` ofrece **Choose version**. Son textos, iconos y colores distintos.
- `Availability.available` significa **audio en la pool global**, no "en mi biblioteca".
  `Track.isLiked`, `Album.isSaved` y `Artist.isFollowed` son ejes aparte.
- `DownloadProgress { percent, downloadedBytes, totalBytes, bytesPerSecond, etaSeconds }`, todos
  opcionales. **El cliente no inventa ninguno**: si el mock no lo da, la UI no lo muestra.
- `TrackListItem { track, artwork, availability, downloadProgress?, playbackState, duration,
  availableActions }`. `availableActions` se **deriva** de `availability` + permisos en una única
  función `trackActionsFor(item, permissions)` en `domain/track_list.dart`. Ninguna pantalla
  reimplementa esa derivación.
- `TrackListDownloadSummary { total, available, downloading, queued, needsPick, failed, cancelled }`.
  La cabecera de detalle muestra el resumen agregado; cada fila muestra su estado individual.
  **`cancelled` no es derivable de la lista.** `Availability` no tiene un estado `cancelled`, porque
  una pista cancelada vuelve a `notAvailable`: la cancelación es una propiedad de la **solicitud**,
  no de la pista. Por eso `TrackListDownloadSummary.from(items)` devuelve siempre `cancelled = 0`, y
  el contador real lo aporta `downloadsController` a partir de su propio historial de solicitudes,
  que es quien sabe cuántas relaciones del bulk canceló el usuario (`D-82` §14).

Acciones por pista (`D-11`), en este orden en el menú:
`Play next` · `Add to queue` · `Add to playlist` · `Like`/`Unlike` · `Go to album` · `Go to artist` ·
acción de descarga derivada del estado.
Se abre con `⋯` y pulsación larga en móvil; con `⋯` y clic derecho en desktop.

Permisos (`D-05`, `D-24`): `Permission` es un enum con `usersRead`, `usersInvite`, `usersDisable`,
`downloadsManage`, `downloadsRequest`, `serverSettingsRead`, `serverSettingsWrite`, `ownerOnly`,
`libraryRead`, `playlistManageOwn`, `playbackUse`, `profileManageOwn`. El rol es un **conjunto de
permisos**, no una comparación de cadenas. La UI consulta `permissions.contains(...)`, nunca
`role == 'admin'`.

---

## 6. Estado y providers

Un controlador por dominio, todos `Notifier` de Riverpod 3, todos en `state/`.

| Provider | Qué guarda | Notas |
|---|---|---|
| `sessionControllerProvider` | fase de conexión, servidor, usuario, permisos, `rememberDevice` | fases: `disconnected`, `checking`, `serverOk`, `authRequired`, `serverError`, `incompatible`, `authenticated` |
| `catalogControllerProvider` | catálogo mock: artistas, álbumes, pistas, disponibilidad global | fuente de verdad de `Availability` |
| `libraryControllerProvider` | likes, playlists, álbumes guardados, artistas seguidos, historial, recently added | **privado por usuario** (`D-03`, `D-18`) |
| `playbackControllerProvider` | pista actual, `PlaybackState`, posición simulada, shuffle, repeat, volumen | posición avanzada por `Ticker` determinista |
| `queueControllerProvider` | cola, `Playing from`, reordenar, quitar, limpiar | |
| `downloadsControllerProvider` | solicitudes del usuario, bulks, progreso simulado, `needsPick` | implementa la semántica de `Download all` de `D-82` §7 |
| `lastFmControllerProvider` | `notLinked`/`linking`/`linked`/`warmingUp`/`error`, scrobbles recientes | `D-42`, `D-49` |
| `adminControllerProvider` | usuarios, invitaciones, cola global, almacenamiento, proveedores | visible solo con permisos |
| `importControllerProvider` | flujo de importación de Spotify: url → preview → progreso → resumen | `D-30`, `D-31` |
| `toastControllerProvider` | mensaje actual, 2,6 s | |
| `uiFlagsControllerProvider` | **interruptores de demostración de M0** | ver §8 |

Regla de `D-22`: **sesión, reproducción, cola, usuario y biblioteca viven fuera del shell**.
Cambiar de shell no puede perder ni duplicar ese estado. Ningún controlador conoce el shell.

Regla de `D-15`: vincular o desvincular Last.fm hace `ref.invalidate` de los providers derivados
(home, mixes, recomendaciones, estado de la cuenta) y la UI se refresca **sin reiniciar la app**.
Esto se prueba a mano en M0 y es uno de los tests del paquete del owner.

Regla de `D-83` §1: el catálogo mock guarda el estado **global** de adquisición y la UI consume una
**proyección por usuario**. Una pista que otro usuario está descargando se ve como `notAvailable`
con acción **Download**; al pulsarla, el usuario pasa a ser solicitante y **entonces** ve el
progreso. La función de proyección está en `domain/track_list.dart` y tiene test unitario propio.

---

## 7. Datos simulados

Base: `ui-map.md` §5, corregido por las decisiones.

- **Catálogo:** las 10 pistas del prototipo (AC/DC, Metallica, Guns N' Roses, Led Zeppelin, Queen),
  ampliadas a artistas con discografía completa para poder probar la página de artista (`D-08`) y
  los índices de biblioteca (`D-18`). Mínimo: 5 artistas, 12 álbumes, 60 pistas.
- **Estados iniciales:** `thunder` → `notAvailable`, `welcome` → `queued`, `rhapsody` → `failed`,
  una pista en `needsPick` con 3 candidatos, una en `downloading` con progreso vivo, el resto
  `available`. Debe existir al menos **una lista que mezcle los siete estados a la vez**.
- **Pista descargada por otro usuario:** al menos una en `downloading` global cuyo solicitante no es
  el usuario actual, para poder probar la proyección de privacidad de `D-83`.
- **Playlists:** Gym, Rock Classics y Late Night, con el número de pistas **coherente** con su
  contenido real. La incoherencia "28 songs / 6 songs" del prototipo **no se reproduce**.
- **Usuarios admin:** joel (Owner), marta (Admin), luis (Listener), ana (Invited), `@melora.io`.
- **Servidor:** `music.melora.io`, v1.6.2. Los contadores globales del prototipo
  ("12,480 tracks · 186 albums") son **estadísticas de instancia** y solo aparecen en
  Administración. En "Your library" los contadores son **del usuario** (`D-03`).
- **Credenciales del mock:** usuario `joel`, contraseña `melora` — constante evidente, documentada
  aquí y en el paquete de pruebas. Cualquier otra combinación produce el error de login.
- **Reloj:** `MockClock` con instante fijo `2026-09-16T09:41:00Z`, que además explica el "9:41" de la
  status bar del prototipo. Toda fecha relativa ("Added 3 days ago") se calcula contra él.

---

## 8. Cómo se alcanzan los estados transversales

M0 debe permitir al owner **ver** loading, vacío, error, restringido y deshabilitado. Como no hay
backend, se llega a ellos de dos formas, y ambas deben existir:

1. **Por datos.** Un usuario sin playlists ve el estado vacío de playlists. Un usuario sin Last.fm
   ve el aviso de vinculación. Un Listener no ve Administración.
2. **Por el panel de demostración de M0.** Una entrada **claramente marcada como herramienta de
   desarrollo de M0** dentro de Ajustes, llamada `M0 demo states`, que permite forzar: rol efectivo
   (Owner / Admin / Listener), estado de Last.fm, estado de cada bloque de Home (loading / vacío /
   error), estado de conexión (ok / auth required / servidor incompatible / error de red / HTTP en
   red local) y el estado de cada pista de la lista de demostración.

El panel `M0 demo states` es **andamiaje de M0**. Se elimina, o queda tras un flag de compilación de
desarrollo, en cuanto exista backend real. Queda registrado aquí para que su retirada sea una tarea
explícita y no un olvido.

---

## 9. Inventario de pantallas de M0

Cobertura obligatoria de `implementation-plan.md` §4. Cada fila se valida a mano en el Owner Test
Package. `M` = existe en móvil · `D` = existe en desktop.

### 9.1 Móvil (shell propio: contenido + mini-player + bottom nav de 5 pestañas)

| # | Pantalla | Estados que hay que poder ver |
|---|---|---|
| 1 | Splash | animación y paso automático a Connect |
| 2 | Connect to your server | reposo · comprobando · ok · auth required · servidor incompatible · error de red · **aviso de HTTP en red local** (`D-48`) · escanear QR (`D-27`: solo URL) |
| 3 | Login | reposo · validación · cargando · credenciales incorrectas · `Remember this device` · `Change server` |
| 4 | Home | normal · **sin Last.fm** (aviso de vinculación, `D-14`) · **warming up** (`D-49`) · loading · error · vacío |
| 5 | Search | reposo (recientes + Browse) · escribiendo · resultados `On your server` / `Not on your server yet` · sin resultados · error · **URL de Spotify detectada** (`D-30`) |
| 6 | Album | hero, Play, Shuffle, Download all, **Save album / Remove** (`D-18`), lista con estados mezclados, resumen agregado |
| 7 | Artist | discografía completa (`D-08`), Follow/Unfollow (`D-12`), top tracks, álbumes, artistas similares |
| 8 | Playlist | propia (editable) · mix del sistema (solo lectura + `Save as playlist`, `D-13`) · importada (con `Re-sync`, `D-31`) · vacía |
| 9 | Library (hub) | filas Liked songs, History, Playlists, Albums, Artists + Recently added |
| 10 | Índice de Playlists | lista, orden (recientes/alfabético), vacío, **Create playlist**, **Import playlist** (`D-18`, `D-21`, `D-30`) |
| 11 | Índice de Albums | grid, orden, vacío |
| 12 | Índice de Artists | grid, orden, vacío |
| 13 | Liked songs | badge `Only you can see this`, pistas sin audio marcadas como pendientes (`D-38`), vacío |
| 14 | History | agrupado por día, vacío |
| 15 | Create playlist | nombre, descripción, validación, portada automática en mosaico (`D-10`, `D-41`) |
| 16 | Edit playlist | renombrar, descripción, reordenar, quitar pistas, borrar playlist con confirmación |
| 17 | Downloads | vacío · Downloading · Queued · **Needs your pick** · Failed · progreso con MB, MB/s y ETA · cancelar la solicitud propia |
| 18 | Needs your pick | 3 candidatos con confianza **Alta/Media/Baja** (`D-33`: **nunca** un porcentaje) · elegir · cancelar |
| 19 | Player completo | portada, progreso, shuffle/repeat, ♥, `Add to playlist`, `Queue`, ficha técnica real (`D-37`) |
| 20 | Queue | Now playing, Next up, arrastrar para reordenar, quitar, `Clear`, `Playing from` + `Open` |
| 21 | Profile | avatar, stats del usuario, tarjeta del servidor, bloque de Administración **solo con permisos** |
| 22 | Subvistas de perfil | Edit profile · Account · Appearance · Notifications · Privacy (`D-45`: aviso de atribución) · Devices (`D-28`: sesiones activas, cerrar una/otras/todas) · Help |
| 23 | Settings | Playback · Downloads · General · `M0 demo states` · Sign out |
| 24 | Linked accounts → Last.fm | no vinculado · vinculando · vinculado · **warming up** · error · desvincular con confirmación · `Recently scrobbled` · **atribución de Last.fm** (`D-50`) |
| 25 | Spotify import | pegar URL · vista previa · opción `Download missing tracks` (activada por defecto) · progreso · **resumen final** con encontradas/descargadas/existentes/pendientes/needs pick/fallidas (`D-30`) · **error de proveedor caído** (`D-40`) |
| 26 | Administración | Users (invitar, desactivar, eliminar, cambiar rol, transferir Owner) · Invitations · Download queue global con atribución (`D-45`) · Storage · Sources/Providers con estados **sin mostrar nunca el secreto** (`D-29`) |
| 27 | Track actions | hoja inferior con las 7 acciones de `D-11` |
| 28 | Add to playlist | hoja inferior con las playlists del usuario + crear nueva |

### 9.2 Desktop (shell propio: barra de título + sidebar 250 px + contenido + panel derecho 312 px + barra de reproducción)

Mismo inventario funcional, con estas diferencias obligatorias:

- **Sí existen en desktop** (`D-19`, `D-20`): conexión al servidor y login, con **interfaz propia de
  desktop**, no una copia de la móvil; y **Administración como entrada propia del sidebar**, visible
  solo con permisos.
- **No existe** la pestaña Profile: el avatar lleva a Settings (`D-20`).
- **Sidebar** (`D-21`): se elimina la entrada fija `Playlist`; se mantienen la lista rápida de
  playlists y el `+`; `Your Library` gana una pestaña **Playlists**.
- **Listas de pistas** en formato tabla: `#`, Title, Album, State, Time, acción, ♥, ✕.
- **Panel derecho** con pestañas `Now playing` (ficha técnica + `Go to artist`) y `Queue`, plegable.
- **Barra inferior** siempre visible: seek por clic, volumen, mute, badge de calidad **real**.
- **Adaptación al ancho** (`D-22`): ≥1280 completo · <1280 panel derecho en overlay · <1100 sidebar
  compacto a iconos · mínimo 960×600.
- **Menú contextual** con clic derecho en las filas de pista (`D-11`).
- **Navegación** (`D-17`): historial tipo navegador con atrás, adelante, botones laterales del ratón
  y `Alt+←` / `Alt+→`.
- **Diálogo de versión** (`Needs your pick`) como **modal centrado con Cancel**, no hoja inferior.
- **Toast** centrado abajo, encima de la barra de reproducción.

### 9.3 Controles visibles pero deshabilitados en M0

Solo estos. Cada uno con su texto de apoyo:

| Control | Motivo | Se habilita en |
|---|---|---|
| `Scan QR code` en Connect | necesita cámara y un servidor real que emitir | M3 |
| `Re-sync` en playlist importada | necesita el proveedor de importación real | M20 |
| Selector de idioma | no hay catálogo de textos localizado en M0 | por decidir |

### 9.4 Eliminado por decisión: no se implementa ni se deja como control muerto

| Elemento del prototipo | Decisión |
|---|---|
| `Keep offline copies`, `Offline copies 38` | `D-04`: offline fuera de v1 |
| `New release from artists you follow` | `D-12`: detección de lanzamientos fuera de v1 |
| `Music folder`, `Scan automatically`, `Watch for file changes` | `D-16`: escaneo local fuera de v1 |
| `Visible to other accounts`, `Share what I play` | `D-46`: nada social en v1 |
| Opciones de FLAC / lossless / 24-96 | `D-37`: no se promete lo que la fuente no da |
| Porcentaje exacto de coincidencia (`87 %`) | `D-33`: se muestra Alta / Media / Baja |
| `Albums 186` dentro de `Your library` | `D-03`: los contadores de biblioteca son del usuario |
| Rail de accesos directos, chips de estado de conexión, marco de dispositivo, editor de `isAdmin` | `ui-map.md` §6: solo del prototipo |
| Escalado del stage de desktop | `ui-map.md` §6: solo del prototipo |
| Semáforos de macOS en la barra de título | Windows usa su propio cromo de ventana |

---

## 10. Rutas

Nombres estables; el deep link se soporta desde el principio (`D-17`).

```
/splash  /connect  /login
/home  /search  /library  /downloads  /profile          (pestañas móvil)
/album/:id  /artist/:id  /playlist/:id  /mix/:id
/library/playlists  /library/albums  /library/artists  /library/liked  /library/history
/playlist/new  /playlist/:id/edit
/downloads/pick/:requestId
/player  /queue
/settings  /settings/:section
/settings/linked-accounts/lastfm
/import/spotify
/admin  /admin/:section
```

En móvil, las cinco pestañas son ramas de un `StatefulShellRoute` con **pila y posición de scroll
propias** (`D-17`). En desktop, una pila global con adelante/atrás.
`/player` y `/queue` son pantallas completas en móvil y **no son rutas en desktop**: allí son el
panel derecho.

---

## 11. Convenciones de código

- Identificadores y textos de UI en **inglés**; comentarios y documentación en **castellano**, como
  el resto del repositorio.
- Textos de UI centralizados en `ui/strings/app_strings.dart`, con una sola entrada por texto y las
  divergencias móvil/desktop resueltas ahí (`mobile-desktop-differences.md` §9), nunca en el widget.
  M0 entrega solo inglés, estructurado para añadir castellano después.
- Widgets `const` siempre que sea posible. Nada de `setState` en pantallas con estado compartido:
  ese estado vive en un controlador.
- Un widget público por fichero, con el nombre del fichero en `snake_case`.
- Prohibidos los colores, tamaños y radios literales fuera de `app/theme/`.
- Prohibido `print`; para trazas de desarrollo, `debugPrint` y solo si aporta.
- Cada bloque entregado deja `flutter analyze` limpio y sus tests en verde.

---

## 12. Pruebas de M0

M0 no tiene backend, así que la verificación automática cubre lo que sí es verificable:

| Tipo | Qué cubre | Mínimo exigido |
|---|---|---|
| Unitarios de dominio | derivación de acciones por estado, proyección de privacidad de `D-83`, resumen agregado, semántica de `Download all` (`D-82` §7, incluida la idempotencia) | 1 test por regla |
| Unitarios de estado | cada controlador: transiciones, invalidación de Last.fm (`D-15`), independencia shell/estado (`D-22`) | 1 por controlador |
| Widget | cada estado transversal de §9: loading, vacío, error, restringido, deshabilitado | 1 por estado por pantalla con estado propio |
| Navegación | los dos grafos de `ui-map.md` §1.4 y §2.4, pilas por pestaña, atrás/adelante en desktop, deep links | 1 por arista declarada |
| Golden | **no** en M0 | — |

No se usan golden tests en M0: el diseño todavía puede cambiar con la validación del owner y unos
golden fijados antes del `UI_GATE` solo generarían ruido.

---

## 13. Pendiente de confirmación del owner (no bloquea M0)

1. **Fuente Plus Jakarta Sans.** Empaquetar el fichero SIL OFL en `assets/fonts/` da fidelidad
   tipográfica real. Hasta que se apruebe, se usa la fuente del sistema con los mismos pesos y
   tamaños.
2. **Idioma de la UI.** M0 entrega inglés. El prototipo trae inglés y castellano; no hay decisión.
3. **Cromo de ventana en Windows.** El prototipo dibuja semáforos de macOS. M0 usa el cromo nativo
   de Windows y mantiene dentro de la app los botones ‹ › y el campo de búsqueda.
4. **Retirada del panel `M0 demo states`**, que es andamiaje y debe desaparecer con el backend real.
