# M8 — Biblioteca privada: base de la biblioteca e historial de escucha

> Estado: **plan cerrado para implementación**, escrito el 2026-10-16 y puesto
> al día el mismo día con las respuestas del owner (D-171 a D-173) y la
> confirmación del orquestador sobre `user_state` (§2.1). Sin código.
> Decisiones que lo fijan: **D-163** (alcance: base + historial), **D-164**
> (descargar no es biblioteca), **D-165** (Catalogue se queda hasta M10),
> **D-166** (Liked/Albums/Artists/Playlists vacías de verdad), **D-167**
> (criterio de Last.fm), **D-168** (se guarda todo, se ven 30 días), **D-169**
> (no se borra), **D-170** (sesión privada de 6 h), **D-171** (Privacy:
> «Private session» sustituye a «Keep listening history», sin «Clear my
> history», candado en el avatar), **D-172** (la sesión privada se apaga a las
> 6 h, al desactivarla o al cerrar la app), **D-173** (la sesión privada es de
> cada dispositivo y vive solo en el cliente); y las anteriores que cita
> `docs/discovery/m8-library-discovery.md` §3 (D-03, D-18, D-21, D-43, D-45,
> D-46, D-47, ADR-0005 §16.3, ADR-0011 §3 y §10.4, ADR-0003 módulos 6 y 9).
> ADR: **ADR-0022** (`docs/decisions/0022-listening-events-and-private-session.md`).
> Esta especificación no lo copia: remite a él y asigna cada condición a una
> pieza.
> Depende de: M6 (catálogo), **M17/M18** (reproducción real, que es quien produce
> las escuchas: D-163), M7 (filas de búsqueda y página de género, que pasan
> contexto).
> Fuentes ya escritas que **no se redescubren**: el discovery de M8 (§1-4 y §6)
> y la investigación `docs/discovery/listening-history-research.md`.

## 1. Lo que se midió al escribir el plan, y cambia el encargo

Hechos con cita, para que los encargos no los re-deriven.

### 1.1 Servidor

- Tablas por usuario hoy (`MeloraServer/src/melora/data/user_scoped_tables.py`):
  `session`, `user_permission_grant`, `job_requester`, `recent_search`. Ninguna
  de biblioteca ni de historial.
- Plantilla más cercana: `recent_search`, migración
  `migrations/versions/0019_recent_search.py` (FK `app_user` con
  `ON DELETE CASCADE`, índice `(user_id, …DESC)`, `GRANT` mínimos con
  `validate_role_name(load_settings().db_app.user)`).
- **Última migración: `0022_catalog_materialization_insert.py`.** La de M8 es
  **`0023`** (la única: la sesión privada no toca el servidor, D-173).
- El `TRUNCATE` de `tests/integration/test_owner_bootstrap.py` (L111-113) lista
  las tablas a mano y **falla a propósito** si falta una con FK a `app_user`
  (`.claude/rules/server.md`).
- `interfaces/http/track_row.py` L369-371 emite
  `user_state: {is_liked: false, in_library: false, added_at: null}` fijo.
- `platform/logging.py` `MediaTicketRedactionFilter` (L45-73) **ya tapa toda la
  query** de la línea de acceso de Uvicorn. Un `cursor` en la query no sale en
  logs sin trabajo nuevo; un identificador **en la ruta** sí saldría (por eso
  M7 añadió `redact_external_page_path`). Consecuencia de diseño: ningún
  endpoint de M8 lleva datos privados en la ruta.
- ADR-0012 §4 **ya fija** qué reporta el cliente para poder aplicar las reglas
  de Last.fm: identidad de pista, **duración real** y **tiempo efectivamente
  reproducido acumulado** (no posición final, para que un `seek` no cuente), y
  el `timestamp` es el **inicio** de la reproducción. Y su regla 2: un evento
  fuera de la ventana de scrobble (14 días) **sí** entra en el historial.
- Paquetes de `src/melora/`: `platform, data, migrations, interfaces, worker,
  entrypoints, identity, catalog, audit, providers, matching, acquisition,
  media, search`. **No existe** el módulo 9 (Playback & History) ni el 6
  (Library).

### 1.2 Cliente

- `state/playback_controller.dart`: `playbackTickInterval = 1 s` (L63). En la
  rama real de `_onTick` (L820-828) solo copia `_realAudioPlayback.position` al
  estado; **nadie acumula tiempo reproducido**. El final real llega por
  `_handleRealTrackEnded` (L847). `playTrack` (L312) recibe `fromLabel` y
  `fromRouteTarget`, **cadenas de UI**, no un contexto tipado.
- `playback/real_audio_playback.dart`: el vigía tictea cada 5 s (L47); la
  posición del motor vale **cero** en el instante de `completed` en Windows
  (`just_audio_media_kit`, L91-101). No se puede leer «cuánto sonó» al final:
  hay que acumularlo mientras suena.
- `significantPlaybackProgress = 30 s` (L146) ya cita el criterio de Last.fm
  como «versión mínima adelantada» de esta contabilidad; `docs/improvements.md`
  bloque 16 registra la deuda que M8 paga.
- Almacenamiento local disponible: **solo `flutter_secure_storage`** (pubspec
  L14). No hay `shared_preferences`, `sqflite`, `path_provider` ni `uuid`.
- `features/settings/settings_screen.dart` `_PrivacyView` (L432-485): toggles
  locales «Keep listening history» y «Use my history for recommendations» y el
  botón destructivo «Clear my history» que llama a
  `libraryController.clearHistory()`. **Lo abren las dos shells**: el perfil
  móvil (`profile_screen.dart` L119-120) y el escritorio
  (`desktop_settings_screen.dart` L95-97, misma sección `privacy`).
- **Corrección al discovery:** su L13 dice que «Clear my history» no está en
  los prototipos. **Sí está**: `Melora App.dc.html` L1247-1255 (sub `privacy`:
  `shareListening`, `keepHistory`, `useHistory` y la acción `clearHistory`;
  CAP-098, UI-Q61). Resuelto por **D-171** (§2.5).
- Home: móvil `home_screen.dart` L145 y escritorio `desktop_home_screen.dart`
  L143 pintan «Recently played» como **álbumes** derivados de
  `library.history` (mock), sin repetir. `_BecauseYouPlayed` (L150, L443) lee
  el mismo historial pero solo sale con `personalized` (mixes/recomendaciones,
  M23).

## 2. Decisiones

### 2.1 Base de la biblioteca (punto 1 del encargo)

**Qué sirve el servidor en M8 a la biblioteca: nada nuevo salvo el historial.**
Decidido (confirmado por el orquestador el 2026-10-16, sobre D-166).

- **Contadores** de Liked songs, Your playlists, Albums y Artists: **0 por
  construcción** (D-166). **No hay endpoint de contadores en M8**: un
  `GET /me/library` que devolviera cuatro ceros fijos sería atrezo con forma de
  contrato, justo lo que D-166 prohíbe. El endpoint de resumen nace con su
  primer productor (M9 playlists o M10 likes). El cliente pinta 0 desde un
  `LibraryState` **vacío de verdad** (sin semilla).
- **`user_state` en `track_row`**: se queda como hoy, `false/false/null`, y
  **eso es el valor real** en M8: ningún usuario puede tener likes ni guardados
  porque esas funciones no existen (D-166). **No hay composición nueva de
  `user_state` en el servidor en M8**; nace con M9/M10. El comentario de
  `track_row.py` L369-370 pasa a citar D-166/M10 (pieza S4, que ya toca ese
  fichero).
- **Modelos del cliente** (`m6-catalog.md` §6.5): `isLiked` (Track),
  `isSavedByUser` (Album) e `isFollowedByUser` (Artist) salen del objeto de
  catálogo a un `UserState` hermano que se mapea de `user_state` de la fila.
  Es el trabajo real de «`user_state`» en M8 (D-163). Una pieza **por modelo**
  (C9a-c) por la lección de los catorce ficheros (`agent-boundaries.md`, M17
  D-122). Antes de tocar nada, cada pieza comprueba si el `TrackListItem` del
  cliente ya mapea `user_state` desde M6/M7; si sí, la pieza se reduce a quitar
  el campo y redirigir lectores.
- **Filas que existen y qué muestran:**

| Fila / pestaña | Móvil (hub) | Escritorio (pestaña) | Dato en M8 |
|---|---|---|---|
| Liked songs | sí, «0 songs», vacío del diseño (CAP-062) | sí | vacío real (M10) |
| History | sí, subtítulo «Last 30 days» | sí | **real** (§2.4) |
| Your playlists | sí, 0 | sí (D-21) | vacío real (M9) |
| Albums | sí, 0 | sí | vacío real (M10) |
| Artists | sí, 0 | sí | vacío real (M10) |
| Recently added | estado vacío actual | — | vacío real (D-164, D-47) |
| Catalogue | se queda (D-165) | se queda | catálogo de M6 |

- **Se retira de `mock/mock_library.dart`** la siembra de `LibraryState`
  (`likedTrackIds`, `playlists`, `savedAlbumIds`, `followedArtistIds`,
  `history`, `recentlyAdded`) y **`clearHistory()`** (D-169). Los mutadores de
  M9/M10 (`toggleLike`, CRUD de playlist, `toggleSavedAlbum`,
  `toggleFollowedArtist`, `saveMixAsPlaylist`) **no** se borran a ciegas: la
  pieza C8 hace `grep` de sus llamadas; si otra pantalla todavía mock depende
  de ellos se quedan, operando sobre el estado vacío, y se anota cuáles. El
  fichero `mock_library.dart` se borra solo si queda sin uso.
- **Catalogue se queda** (D-165) y el comentario desfasado de
  `library_hub_screen.dart` L154-157 («M7 la sustituye») pasa a citar D-165.
- `LibrarySort` «por artista» (D-18, T7 del discovery): **fuera de M8**; solo
  ordena listas que en M8 están vacías. Va con M10.
- «Your plays» y «Added» del panel Now playing (CAP-089): **fuera de M8**.
  «Your plays» se podría contar desde `listen`, pero no está pedido en D-163 y
  añade un endpoint; queda anotado como candidato barato para M10.

### 2.2 Modelo de datos del historial (punto 2)

Vive en el **módulo 9, Playback & History** (ADR-0003, D-163): paquete nuevo
`melora/playback/` (store y servicio de escuchas). La biblioteca (módulo 6)
**no** tiene código de servidor en M8.

Tabla **`listen`**, migración **`0023_listen`** (pieza S1):

| Columna | Tipo | Notas |
|---|---|---|
| `id` | UUID PK | generado por el servidor (UUIDv4) |
| `user_id` | UUID NOT NULL | FK `app_user(id)` **`ON DELETE CASCADE`** (D-24) |
| `client_listen_id` | UUID NOT NULL | lo genera el cliente por reproducción; **`UNIQUE (user_id, client_listen_id)`** es la idempotencia |
| `track_id` | UUID NOT NULL | FK `track(id)` **`ON DELETE RESTRICT`**: M24 (merge/rebind) tendrá que reapuntar escuchas igual que el resto de referencias; perder historial en silencio no es aceptable |
| `started_at` | timestamptz NOT NULL | inicio de la reproducción, reloj del cliente en UTC (ADR-0012 §4) |
| `played_ms` | integer NOT NULL | tiempo efectivamente reproducido al cualificar |
| `duration_ms` | integer NOT NULL | duración que usó la regla |
| `context_kind` | text NOT NULL | CHECK con tupla literal **`_LISTEN_CONTEXT_KINDS = ("album", "artist", "search", "genre", "other")`** (nombre que lee el test de arquitectura, `server.md`) |
| `context_album_id` | UUID NULL | FK `album(id)` `ON DELETE SET NULL` |
| `context_artist_id` | UUID NULL | FK `artist(id)` `ON DELETE SET NULL` |
| `context_genre` | text NULL | CHECK `IN ('rock','metal','classical')` |
| `recorded_at` | timestamptz NOT NULL | `DEFAULT now()` |

- **CHECK de la regla D-167 en la propia tabla:**
  `duration_ms > 30000 AND played_ms >= LEAST(duration_ms / 2, 240000) AND played_ms <= duration_ms + 5000`.
  Solo se guardan escuchas que cuentan (§2.3); la base lo garantiza aunque un
  camino futuro se salte el servicio.
- CHECK de coherencia del contexto: `album` ⇒ solo `context_album_id` puede ir
  no nulo; `artist` ⇒ solo `context_artist_id`; `genre` ⇒ solo
  `context_genre`; `search`/`other` ⇒ los tres nulos. (Con `SET NULL` un
  `album` puede quedar con el id nulo: válido, el estante lo salta.)
- **Sin dispositivo ni sesión**: no hace falta para mostrar ni para M22; una
  FK a `session` además se llevaría el historial al cerrar sesión. Minimización.
- Índice `ix_listen_user_started ON listen (user_id, started_at DESC, id DESC)`.
- **Privilegios** de `melora_app`: **`SELECT, INSERT`** y nada más. Sin
  `UPDATE` (una escucha no cambia) ni `DELETE` (D-169). El borrado con la
  cuenta llega por la cascada desde `app_user`, que ejecutan los disparadores
  de integridad referencial con los permisos del dueño de la tabla, no del rol
  que borra: **lo comprueba T1** (borrar un usuario con el rol `app` se lleva
  sus escuchas aunque `app` no tenga `DELETE` sobre `listen`). El worker: nada.
- Registro: `"listen": "user_id"` en `USER_SCOPED_TABLES` y `listen` en el
  `TRUNCATE` de `test_owner_bootstrap.py`. La pieza corre la **batería de
  integración completa** (`server.md`).
- Retención: **ninguna** (D-168). No hay purga.

### 2.3 Ingesta (punto 3)

**Quién decide.** El cliente **mide** y **pre-filtra**; el servidor **decide**
(D-43, ADR-0012 §4). En concreto (ADR-0022 decisión 1):

1. El cliente acumula el tiempo efectivamente sonado de cada reproducción
   (§2.3.1) y, en el instante en que alcanza el criterio de D-167 con la
   duración que conoce, **encola una escucha** con lo medido. Una reproducción
   produce **como mucho una** escucha. Lo que no llega al criterio (saltos)
   **no se envía**: el servidor no necesita saber qué saltó el usuario en M8, y
   no recogerlo es minimización (si M23 quiere saltos, será su ADR).
2. El servidor **vuelve a aplicar** la regla sobre `duration_ms` y `played_ms`
   recibidos. Si no cuenta, responde `not_counted` y **no guarda nada**.

**Por qué al cualificar y no al terminar la pista:** con envío al final, una
app cerrada a mitad de canción (lo normal) pierde la escucha salvo que el
cliente persista el acumulador en vuelo cada pocos segundos. Al cualificar, lo
único que hay que persistir es una escucha ya cerrada. Para el historial y para
el scrobble (ADR-0012 §4: duración, tiempo reproducido, inicio) basta.

#### 2.3.1 Dónde se engancha en el cliente

- **Identidad de la reproducción.** `PlaybackSessionState` gana un
  identificador de reproducción que cambia en cada **reproducción nueva**
  (`playTrack`, avance o retroceso de cola, encadenado natural, y **cada vuelta
  de repetir-una**) y **no** cambia en pausa/reanudar, `seek` ni recarga del
  vigía. Junto a él, si la pista es real (`_isRealTrack`): las pistas mock de M0
  no tienen `track_id` del servidor y **nunca** emiten escuchas.
- **Acumulador** (un `Notifier` propio, no dentro de `PlaybackController`, que
  ya es grande): escucha el estado; mientras `playing` y con el mismo
  identificador, suma el avance de posición entre dos estados **solo si está
  entre 0 y 2 × `playbackTickInterval`**. Un salto mayor (seek adelante) o
  negativo (seek atrás) no suma: es ADR-0012 §4, «tiempo acumulado, no
  posición». Pausa no suma porque no hay ticks.
- **Duración**: la que dé el motor si es > 0; si no, `track.duration` del
  catálogo (D-126: no siempre coinciden; la diferencia no cambia el umbral de
  forma apreciable). La pieza C3 **mide** qué devuelve cada motor (Android y
  Windows) y lo deja escrito.
- **Marca privada** (§2.5): la reproducción en curso queda marcada privada si
  la sesión privada está activa al empezar **o se activa en cualquier momento**
  mientras dura. La marca no se quita al desactivarla.
- **Cualifica** cuando `duration > 30 s` y `acumulado >= min(duration/2, 240 s)`.
  En ese instante: si la reproducción está **marcada privada**, se descarta y
  **no sale del dispositivo**; si no, se encola `{client_listen_id, track_id,
  started_at, played_ms, duration_ms, context}`. `started_at` = hora UTC del
  dispositivo al empezar esa reproducción.
- **Contexto tipado** (pieza C1): `playTrack` recibe un
  `PlaybackContext {kind: album|artist|search|genre|other, id?}` además de las
  cadenas de UI de hoy, y lo conserva al avanzar en la misma cola, igual que
  `playingFromLabel`. Lo pasan: álbum del catálogo (`album`), artista del
  catálogo (`artist`), búsqueda (`search`), página de género (`genre`, con su
  slug); el resto (páginas externas, Catalogue, cola manual sin origen) =
  `other`.
- **`client_listen_id`**: UUIDv4 generado con `Random.secure()`; no hace falta
  el paquete `uuid`.

#### 2.3.2 Contrato

```
POST /api/v1/me/listens
{"items": [
  {"client_listen_id": "<uuid>", "track_id": "<uuid>",
   "started_at": "2026-10-16T18:03:12Z", "played_ms": 95000, "duration_ms": 190000,
   "context": {"kind": "album", "id": "<uuid>"}}
]}
-> 200 {"results": [{"client_listen_id": "<uuid>", "status": "recorded"}]}
```

- **Autenticado**; cada usuario solo escribe en lo suyo (el `user_id` sale del
  token, nunca del cuerpo).
- `items`: **1 a 50** (el lote de Last.fm, ADR-0012 §4). Más, o cuerpo
  malformado: **422** entero, sin escribir nada.
- **Cuerpo acotado antes de leerlo**: 64 KiB (50 ítems caben de sobra). Por
  encima, 413 sin parsear. Es el hallazgo abierto de M7 §5.1 punto 6 («el
  cuerpo se lee antes de acotarlo»): aquí se resuelve desde el principio.
- **Respuesta por ítem**, en el mismo orden, siempre 200 si la forma es
  válida:
  - `recorded`: guardada.
  - `duplicate`: ya existía `(user_id, client_listen_id)`. El cliente la da por
    entregada. **Un `client_listen_id` de otro usuario no es duplicado para
    mí** (la clave incluye `user_id`).
  - `not_counted`: no cumple D-167 con lo recibido; no se guarda.
  - `rejected` con `reason` ∈ `unknown_track`, `future`, `too_old`,
    `invalid_context`: no se guarda y **no se reintenta**.
  - **No hay estado `private`**: el servidor no sabe nada de la sesión privada
    (D-173); lo privado nunca llega.
- **Idempotencia**: `INSERT … ON CONFLICT (user_id, client_listen_id) DO
  NOTHING`. Dos envíos simultáneos del mismo id dejan **una** fila (T1, vista en
  rojo sin la restricción).
- **Validación de la hora** (ajustes de entorno, con estos valores por
  defecto):
  - `started_at + played_ms > now + 5 min` ⇒ `future` (no pudo haber sonado
    eso todavía; 5 min absorbe desfase de reloj).
  - `started_at < now − 30 días` ⇒ `too_old`. 30 ≥ los 14 de
    `scrobble_enqueue_window_days`, así que la regla 2 de ADR-0012 §4 sigue
    valiendo (14-30 días: historial sí, scrobble no). Lo que esté fuera de la
    vista de 30 días (D-168) tampoco se vería.
- **Otras validaciones**: `played_ms` y `duration_ms` enteros, `0 < duration_ms
  ≤ 3 h`; `track_id` debe existir en `track` (si no, `unknown_track`). Un
  `context.id` de álbum o artista inexistente **no** rechaza la escucha: se
  guarda con `context_kind = other` (perder la escucha por un contexto roto
  sería peor). Un `kind` desconocido o un slug de género fuera de los tres ⇒
  `invalid_context`.
- **Límite de ritmo por usuario**: 30 peticiones/min (ajustable). Uso real: una
  escucha cada ≥ 30 s por dispositivo, y los reenvíos van en lotes. Lleno ⇒
  **429** con `Retry-After`; el cliente reintenta más tarde sin perder nada.
- **Sin `audit_event`**: una escucha es `UserPrivateState`; ADR-0006 L403
  prohíbe meterlo en la auditoría.

#### 2.3.3 Escuchas sin conexión (outbox del cliente)

- Cola local **por usuario**, en `flutter_secure_storage` (único almacén que hay;
  además cifrado, y son datos privados). Tope **500** escuchas; al pasarlo se
  descarta la más antigua. Se descartan también las de más de 30 días (el
  servidor las rechazaría). En la cola **solo entran escuchas no privadas**: la
  marca se aplica antes de encolar (§2.3.1).
- Se envía en lotes de hasta 50: al encolar si hay red, al reconectar, al
  arrancar con sesión, y con reintento con espera creciente ante red caída,
  5xx o 429. `recorded`, `duplicate`, `not_counted` y `rejected` **salen** de
  la cola; solo un fallo de transporte o 5xx/429 la deja.
- Lo que ya estaba en la cola antes de activar la sesión privada **se envía**
  (sonó en público).
- **Cierre de sesión**: un intento de envío y lo que quede **se borra**. La
  cola de A no puede sobrevivir en un dispositivo compartido ni enviarse con
  el token de B (mismo motivo que `SessionController._clearUserScopedState`
  para el motor).
- **Riesgo a medir en C4**: si `flutter_secure_storage` en Windows tiene un
  tope de tamaño por clave que no admite 500 escuchas, C4 lo mide y lo dice;
  un almacén distinto es dependencia nueva y **exige ADR**, no se cuela.

### 2.4 Lectura (punto 4)

#### 2.4.1 Historial

```
GET /api/v1/me/history?cursor=<opaco>&limit=50
-> 200 {"items": [
     {"listen_id": "<uuid>", "played_at": "2026-10-16T18:03:12Z",
      "context": {"kind": "album", "id": "<uuid>"},
      "row": { /* TrackListItem de track_row.py, con disponibilidad por usuario */ }}
   ],
   "next_cursor": "<opaco>" | null}
```

- **Ventana: `started_at >= now − 30 días`**, calculada en el servidor (D-168).
  Ventana móvil de 30 × 24 h, independiente de la zona horaria.
- Orden `(started_at DESC, id DESC)`; **cursor opaco** (ADR-0011 §3) que
  codifica la pareja de la última fila; estable aunque entren escuchas nuevas
  mientras se pagina (las nuevas son más recientes que el cursor y no se
  cuelan en páginas siguientes). `limit` 1-100, por defecto 50. Cursor
  malformado ⇒ 422.
- **`row`** es la misma fila de pista que el catálogo y la búsqueda
  (`track_list_item_body` + `derive_row_availability`), así que una entrada del
  historial **se toca y suena** o sigue D-09 si ya no hay audio. Una misma pista
  escuchada dos veces sale **dos veces** (es un historial, no una lista de
  pistas). `item_id` de la fila = `listen_id`.
- **Agrupación por día: en el cliente, con su hora local.** «Today»/«Yesterday»
  solo significan algo en la zona del usuario; el servidor no conoce su zona y
  guardarla sería un dato más. El mock agrupaba por **día UTC**
  (`library_controller.dart` L265-284): se cambia. Grupos: **Today**,
  **Yesterday**, **Earlier this week** (textos del prototipo, M:L1194-1201,
  D:L1098-1102) y, para lo anterior a esta semana dentro de los 30 días, **un
  grupo por día** con la fecha como cabecera (D-168, «agrupados por día»).
  **Esta última parte es propuesta propia** (el owner no respondió Q4): se
  implementa así y **se enseña en el paquete de prueba** como decisión propia.
- Composición (ADR-0003, ADR-0011 §8, T1 del discovery): **la ruta compone**.
  `melora/playback` devuelve escuchas (ids, horas, contexto); la ruta pide las
  filas al catálogo con la función común de `track_row.py`. Ningún módulo
  importa al otro.

#### 2.4.2 «Recently played» de Home

```
GET /api/v1/me/recently-played?limit=10
-> 200 {"items": [
     {"kind": "album",  "album":  { /* forma de lista de /api/v1/albums */ },  "last_played_at": "…"},
     {"kind": "artist", "artist": { /* forma de lista de /api/v1/artists */ }, "last_played_at": "…"}
   ]}
```

- **Contextos**, no pistas (investigación §1.3 y §4.1: las tres apps separan
  el estante de contextos del historial por pista; los dos Home de Melora ya
  pintan álbumes).
- Derivación, sobre las **últimas 500 escuchas de los últimos 30 días** (cota
  del recorrido): contexto `album` ⇒ ese álbum; `artist` ⇒ ese artista;
  `search`/`genre`/`other` ⇒ **el álbum de la pista** si lo tiene
  (`album_track`), si no se salta (las pistas de RS no tienen álbum, ADR-0020
  §1.1). Distintos por `(kind, id)`, el más reciente gana, orden por
  `last_played_at DESC`. `limit` 1-20, por defecto 10. Playlists se añaden en
  M9 con su `kind`.
- Un álbum o artista que ya no exista (SET NULL) se salta.

### 2.5 Sesión privada (punto 5)

**Estado: solo en el cliente, por dispositivo, en memoria** (D-173, D-172;
ADR-0022 decisión 4). Como Spotify, que la describe por aplicación y la termina
«a las 6 horas o al reiniciar Spotify» (investigación §1.4, [O]).

- **El servidor no guarda nada ni recibe nada** de la sesión privada: ni tabla,
  ni endpoint, ni estado de ingesta. Lo que suena en privado **no sale del
  dispositivo**, así que no cuenta para historial, scrobble (M22) ni
  recomendaciones (M23), que es lo que pide D-170. Lo que suene en **otro
  dispositivo** del mismo usuario **sí cuenta** (D-173).
- **Controlador local** (pieza C2): estado `{endsAt: DateTime?}` **solo en
  memoria**, nunca en `flutter_secure_storage` ni en disco. Se apaga:
  1. a las **6 h** de activarla: `active = now < endsAt`, comprobado **en cada
     lectura** (no solo con el temporizador, que en un proceso suspendido puede
     llegar tarde); el temporizador solo refresca la interfaz;
  2. al **desactivarla**;
  3. al **cerrar la app** (D-172): al no persistirse, un proceso nuevo arranca
     sin sesión privada. Si el sistema mata la app en segundo plano, cuenta
     como cierre;
  4. al **cerrar sesión** (es estado por usuario; se invalida con el resto).
- Activarla con una sesión ya activa **reinicia** las 6 h (como volver a
  pulsar). No necesita red.
- **Escucha que empezó antes de activarla**: queda **fuera** del historial,
  igual que una que empezó en privado y cualifica tras desactivarla («privada
  en algún momento» **antes de cualificar**, §2.3.1). Si la canción **ya
  contó** cuando se activa, la escucha se queda (D-174: se encola en cuanto
  cuenta, como Spotify). Se enseña en el paquete de prueba.
- Lo que ya estaba en la cola **se envía** (§2.3.3).

**Dónde va el interruptor** (D-171, aprobado por el owner como desviación del
prototipo):

- **Spotify [O]**: móvil, avatar → Settings and privacy → Privacy and social →
  Listening activity → Private Session; escritorio, menú del avatar → Private
  session (investigación §1.4).
- **Melora, las dos shells: la pantalla Privacy que ya existe**
  (`_PrivacyView`; móvil Perfil → Privacy, M:L1247-1255; escritorio Ajustes →
  Privacy, `desktop_settings_screen.dart` L95). Es el equivalente directo de
  la ruta móvil de Spotify y no inventa un menú de avatar que el escritorio de
  Melora no tiene (su avatar abre Ajustes, D:L56).
- **Cambios en esa pantalla (D-171):**
  1. «Keep listening history» (M:L1251) se **sustituye** por **«Private
     session»** con subtítulo «Ends at HH:MM» si está activa, o «Hide what you
     play on this device for 6 hours» si no (textos propuestos, revisables;
     «on this device» porque es por dispositivo, D-173).
  2. «Clear my history» (M:L1254) **desaparece** (D-169).
  3. «Use my history for recommendations» (M:L1252) **se queda como está**:
     preferencia local sin efecto hasta M23, que decide si es real.
  4. El aviso de atribución de D-45 se queda.
- **Candado en el avatar mientras está activa** (D-171): escritorio, barra de
  título (D:L56); móvil, avatar del saludo de Home.

### 2.6 Privacidad y aislamiento (punto 6)

- Toda consulta de `listen` filtra por el `user_id` del token. Ningún endpoint
  acepta un `user_id`.
- **Ningún `/api/v1/admin/*` lee `listen`** (D-45, D-46): la atribución de
  descargas no da acceso al historial.
- **Sin auditoría** de escuchas (ADR-0006 L403).
- **Logs**: ningún log propio con `track_id`, `client_listen_id`, `started_at`
  ni contexto junto al usuario; ningún middleware vuelca el cuerpo de
  `POST /me/listens`. La línea de acceso solo lleva rutas sin datos privados
  (§1.1) y la query ya se tapa entera.
- **Borrado con la cuenta**: cascada desde `app_user` + `USER_SCOPED_TABLES`
  (D-24, ADR-0006 L156 ya lista «historial»).
- **Oráculo de existencia**: `unknown_track` responde si un UUID de pista
  existe. Los ids son UUIDv4 no adivinables y la búsqueda ya oculta las pistas
  ajenas sin audio (D-150); se acepta, pero revisión y auditoría lo nombran.
- **Cliente**: la cola se borra al cerrar sesión; la sesión privada nunca se
  persiste; una reproducción marcada privada nunca entra en la cola ni en
  ninguna petición; el historial en memoria se invalida con el resto del
  estado por usuario.

## 3. Piezas, una por encargo

**Lado:** S = `server-engineer`, C = `flutter-client-engineer`, T =
`test-verifier`. Cada S y C lleva **sus pruebas unitarias** (servidor:
`tests/unit` + `tests/architecture` juntos, `server.md`); las de integración
contra `melora_ci` son **pieza T aparte**. **Toda prueba nueva se entrega vista
en rojo** con la salida pegada y la mutación **revertida antes de informar**
(`agent-boundaries.md` reglas 6 y 7). Sin `git stash`.

**Paralelismo** (`model-policy.md` regla 7): carril servidor y carril cliente
**a la vez**; dentro de cada carril, en secuencia; **nunca dos S a la vez**. Las
T no se solapan con ningún agente de código. Las C solo esperan al **contrato
escrito en §2**, no a las S (con doble mientras la S no exista). **Ninguna
pieza está bloqueada por preguntas abiertas.**

| # | Pieza | Lado | Depende de | Prueba vista en rojo (mínimo) |
|---|---|---|---|---|
| **S1** | Migración `0023_listen` (§2.2: tabla, CHECK de D-167, CHECK de contexto con `_LISTEN_CONTEXT_KINDS`, índice, `GRANT SELECT, INSERT`), registro en `USER_SCOPED_TABLES`, `TRUNCATE` de `test_owner_bootstrap.py`. Corre la batería de integración **entera** | S | — | el test de registro falla sin la entrada; el de arquitectura de la tupla |
| **S2** | `melora/playback/`: función pura de la regla D-167 y validaciones de §2.3.2 (hora, rangos, contexto); store con `ON CONFLICT DO NOTHING` que distingue `recorded`/`duplicate` | S | S1 | mutar el umbral (`<` por `<=`, 240000 por 300000, `/2` por `/3`) pone roja la unitaria de la regla, frontera exacta en 30000/30001 ms y en la mitad |
| **S3** | `POST /api/v1/me/listens` (§2.3.2): auth, cuerpo acotado a 64 KiB **antes** de leer, 1-50 ítems, resultado por ítem, limitador 30/min, sin auditoría | S | S2 | 413 sin parsear con cuerpo grande; 422 con 51 ítems; resultado por ítem en orden |
| **T1** | Integración S1-S3: dos envíos concurrentes del mismo id ⇒ una fila (rojo sin el `UNIQUE`); mismo `client_listen_id` en dos usuarios ⇒ dos `recorded`; `future`, `too_old`, `unknown_track`, contexto inexistente ⇒ `other`; el CHECK rechaza un INSERT directo que no cumple D-167; rol `app` **sin** `UPDATE` ni `DELETE` sobre `listen`; **borrar un usuario con el rol `app` se lleva sus escuchas** | T | S3 | las indicadas |
| **S4** | `GET /api/v1/me/history` (§2.4.1): ventana de 30 días, cursor opaco, `limit`, fila común de `track_row.py` con disponibilidad por usuario; actualiza el comentario de `user_state` en `track_row.py` (§2.1) | S | S2 | escucha de hace 30 días + 1 min no sale; cursor malformado 422 |
| **S5** | `GET /api/v1/me/recently-played` (§2.4.2) | S | S4 | contexto `search` cae al álbum de la pista; pista sin álbum se salta; distintos por `(kind,id)` |
| **T2** | Integración S4-S5: aislamiento (B no ve nada de A); paginación estable con inserciones entre páginas; fila con disponibilidad por usuario (asset ajeno `downloading` ⇒ no disponible); recently-played con álbum borrado se salta | T | S5 | las indicadas |
| **C1** | `PlaybackContext` tipado en `playTrack`, conservado al avanzar; lo pasan álbum, artista, búsqueda y género (§2.3.1) | C | — | contexto se conserva con `next()`; `playTrack` sin contexto ⇒ `other` |
| **C2** | Controlador **local** de sesión privada (§2.5): en memoria, `active = now < endsAt` en cada lectura, temporizador que solo refresca la UI, reactivar reinicia 6 h, se invalida al cerrar sesión; **nada en disco ni en red** | C | — | a las 6 h `active` es falso aunque el temporizador no haya disparado; un controlador nuevo (app reabierta) arranca inactivo |
| **C3** | Identificador de reproducción en `PlaybackSessionState` + acumulador de tiempo sonado + cualificación D-167 + **marca privada** leída de C2 («privada en algún momento»), emitiendo a un sumidero inyectable; **mide** la duración que da cada motor | C | C1, C2 | seek adelante no suma; repetir-una cuenta dos escuchas; pausa no suma; mock de M0 no emite; activar la sesión privada a mitad ⇒ no emite, y desactivarla antes de cualificar tampoco |
| **C4** | Outbox por usuario en `flutter_secure_storage` + repositorio de `POST /me/listens` (§2.3.3): lotes, resultados por ítem, reintento, tope 500, 30 días, borrado al cerrar sesión; mide el tope de Windows | C | C3 | `duplicate` sale de la cola; 5xx la deja; logout la vacía |
| **C5** | Repositorio + controlador del historial (`GET /me/history`, paginación) y **agrupación por día local** pura (§2.4.1) | C | — | 23:30 local de ayer en UTC+2 cae en Yesterday, no en Today |
| **C6** | Pantalla History móvil sobre C5 (grupos, vacío, cargando, error; tocar reproduce con contexto `other`) | C | C5 | — (widget: grupos y vacío) |
| **C7** | Pestaña History de escritorio sobre C5 | C | C6 | ídem |
| **C8** | Hub móvil y Biblioteca de escritorio sin atrezo (§2.1): `LibraryState` vacío, contadores 0, vacíos del diseño, Catalogue se queda, comentario de D-165, retirar `clearHistory` y la siembra; `grep` de los mutadores antes de borrar | C | C5 | contadores 0 sin semilla; fila History lleva a C6 |
| **C9a/b/c** | `UserState` hermano: **una pieza por modelo** — Track (`isLiked`), Album (`isSavedByUser`), Artist (`isFollowedByUser`) — mapeado de `user_state` | C | C8 | fila con `user_state.is_liked = true` se pinta con like (y sin el campo en `Track`) |
| **C10** | «Recently played» de Home móvil y escritorio desde `GET /me/recently-played`; `_BecauseYouPlayed` deja de leer el historial y queda oculto hasta M23 (no mezclar historial real con recomendaciones de atrezo, D-99) | C | C5 | estante vacío no se pinta; artista abre su página |
| **C11** | `_PrivacyView` (D-171): «Private session» sobre C2 en lugar de «Keep listening history», sin «Clear my history» | C | C2, C8 | — (widget: el interruptor cambia C2; no hay «Clear my history») |
| **C12** | Candado en el avatar mientras C2 está activa, dos shells (D-171) | C | C2 | — (widget) |
| **R** | Revisión + auditoría sobre el diff, verificación extremo a extremo (reconstruir `api` y `worker` en Docker antes) y paquete de prueba del owner, que enseña como decisiones propias los grupos por fecha (Q4) y «a mitad de canción queda fuera» (Q5), y como desviaciones del prototipo los cambios de D-171 | — | todo | `milestone-gates.md` |

**Orden propuesto.** Carril servidor: S1 → S2 → S3 → **T1** → S4 → S5 → **T2**.
Carril cliente: C1 → C2 → C3 → C4 → C5 → C6 → C7 → C8 → C9a → C9b → C9c → C10
→ C11 → C12. Las T son pausas en los dos carriles.

**Nota para T1/T2:** `listen.track_id` es `ON DELETE RESTRICT` y `melora_app`
no tiene `DELETE` sobre `listen`, así que un fixture que borre `track`/`album`
en su limpieza fallará si quedó una escucha. Las pruebas limpian `listen` con
el rol propietario o con el `TRUNCATE` del bootstrap.

**Las delicadas:** C3 (el acumulador y la marca privada deciden qué sale del
dispositivo; sus pruebas solo valen vistas en rojo), S3 (frontera nueva de
escritura con cuerpo del cliente) y C4 (datos privados en el dispositivo y su
borrado al cerrar sesión).

## 4. Lo que cierra M8

- El owner reproduce una canción real **más de la mitad** (o 4 min) y aparece
  en **History** bajo «Today», en móvil y escritorio, y su álbum en «Recently
  played» de Home. Una que **salta** a los 10 s no aparece.
- Hace `seek` al final de una canción: no cuenta.
- Escucha sin red (modo avión tras cargar) y, al volver la red, la escucha
  aparece con la hora en que sonó, **una sola vez** aunque la app reintente.
- Activa la **sesión privada** en Privacy de un dispositivo y escucha una
  canción entera: no aparece en History (en ningún dispositivo); el candado se
  ve en ese dispositivo. **En el otro dispositivo**, sin sesión privada, lo que
  suena **sí** aparece (D-173). Al desactivarla, **al cerrar y reabrir la app**
  o a las 6 h, vuelve a registrar (D-172).
- Activa la sesión privada a mitad de una canción **antes de que cuente**
  (antes de la mitad): esa canción no aparece. Si la canción **ya contó**,
  se queda en el historial (D-174, como Spotify).
- Liked songs, Albums, Artists y Playlists salen **con 0 y el vacío del
  diseño**; Recently added vacío; **Catalogue sigue**.
- No hay «Clear my history» ni «Keep listening history» en ninguna parte
  (D-171).
- Un segundo usuario no ve nada del historial del primero, ni el
  administrador.
- Borrar un usuario se lleva sus escuchas.
- Todas las piezas con su prueba vista en rojo; revisión y auditoría sobre el
  diff entregado **antes** del paquete.

### 4.1 Lista que la revisión y la auditoría deben nombrar

1. **Privilegios** de `melora_app` sobre `listen` (`SELECT, INSERT` y nada
   más); la prueba de T1 que borra un usuario con el rol `app` sin `DELETE`
   sobre `listen`.
2. **Cuerpo acotado antes de leer** en `POST /me/listens` (64 KiB, 413) y el
   tope de 50 ítems.
3. **Idempotencia**: `UNIQUE (user_id, client_listen_id)`, `ON CONFLICT DO
   NOTHING`, y que un id ajeno no es `duplicate`.
4. **Validación de la hora** (`future`, `too_old`) y que sus límites son
   ajustes, no literales.
5. **Logs y middleware**: ningún log propio con datos de la escucha; ningún
   volcado de cuerpos; la query de `GET /me/history` (cursor) cubierta por
   `MediaTicketRedactionFilter`; ninguna ruta con datos privados en el path.
6. **Admin y auditoría**: ningún `/admin/*` ni `audit_event` toca `listen`.
7. **Aislamiento** en historial y recently-played.
8. **Oráculo de `unknown_track`** (§2.6): aceptado o cerrado con decisión
   explícita.
9. **Cliente, cola**: se borra al cerrar sesión; la de un usuario nunca se
   envía con el token de otro; vive en almacenamiento cifrado.
10. **Cliente, sesión privada** (D-172, D-173): solo en memoria, nunca en disco
    ni en red; caducidad comprobada en cada lectura; una reproducción marcada
    privada **en algún momento antes de cualificar** no entra en la cola ni
    en ninguna petición (D-174).
11. **El CHECK de D-167** en la tabla coincide con la función de S2 y con la
    del cliente (C3): tres sitios, una regla.
12. `ON DELETE RESTRICT` de `listen.track_id`: anotado para M24.

## 5. Fuera, y por qué

- Likes, guardados, follows (M10) y playlists (M9): sus filas salen vacías
  (D-166). Endpoint de contadores y composición de `user_state` en el
  servidor: con su productor (§2.1).
- Borrar historial (D-169). Retención/purga (D-168).
- Sesión privada en el servidor o sincronizada entre dispositivos (D-173).
- Scrobbling (M22): M8 deja la fila que necesita (inicio, duración, tiempo
  sonado). Now playing en el servidor: M22.
- Saltos como señal de recomendación (M23): no se envían (§2.3).
- «Your plays», «Added» (CAP-089), `LibrarySort` por artista: §2.1.
- «Use my history for recommendations» real: M23.
- Filtros de Recents por tipo (Spotify): no hay podcasts ni audiolibros.

## 6. Preguntas para el owner — respondidas el 2026-10-16

- **Q1 → D-172**: la sesión privada se apaga a las 6 h, al desactivarla **o al
  cerrar la app**, como Spotify.
- **Q2 → D-173**: **por dispositivo, solo cliente**. Quedan fuera la tabla
  `private_listening`, la migración `0024`, `/me/private-session`, el estado de
  ingesta `private` y las piezas de servidor e integración que los cubrían.
- **Q3 → D-171**: aprobado tal como se propuso.
- **Q4 y Q5: sin respuesta.** Quedan las propuestas, dichas como **propias**
  (§2.4.1 grupos por fecha; §2.5 activar a mitad de canción **antes de que
  cuente** la deja fuera, matizado por D-174) y
  se enseñan en el paquete de prueba.
- **Q6 (orquestador)**: confirmado: en M8 no hay endpoint de contadores ni
  composición nueva de `user_state` (§2.1).


## 7. Revisión, auditoría y estado del gate (2026-10-17)

| informe | alcance | veredicto | hallazgos y decisión |
|---|---|---|---|
| revisión servidor | `3e61511..bdca909` | PASS con hallazgos | **H1** hora que desborda ⇒ 500 en el lote; **H2** hora sin zona guardada como hora local; **H3** recently-played con SQL propio y sin visibilidad de artistas. **Hechos** (`7e8ff12`, `814446a`). H4 (regla del cliente distinta) con el cliente; H5-H7 aceptados. |
| auditoría servidor | `3e61511..bdca909` | PASS | **H1** historial y recently-played revelaban pistas y artistas ocultos (D-150) con un UUID conocido ⇒ visibilidad en la ingesta y en el estante (`814446a`); **H2** = revisión H1. I1 (borrado de usuario por `melora_app` y `listen`) anotado para M24a. |
| revisión cliente | `3e61511..e9b716c` | FAIL | **H1 (alta)** C4 quitó el plazo de 5 s del almacén de credenciales ⇒ vuelve (`4c5edb2`); M1 cola borrada por cambio de fase ⇒ sólo por cambio de usuario (`4ff48f9`); L1 regla literal; L6 plazo en la cola; L8 restos. M2, M3 y los demás bajos, aceptados (§23-24 de mejoras). |
| auditoría cliente | `3e61511..e9b716c` | PASS con condiciones | **1** almacén genérico con claves libres ⇒ `ListenOutboxStore` (`7e97dc0`); **3** privada tras cualificar; **H1** escuchas cruzadas entre usuarios ⇒ descarte por usuario (`f1448f5`). 4 y 5 aceptados. |
| re-revisión / re-auditoría | `e9b716c..4ff48f9` | revisión FAIL, auditoría PASS | **H1 (alta)**: `f1448f5` emitía al final y perdía la escucha al cerrar la app, contra §2.3.1 ⇒ **el owner decide D-174** (en cuanto cuenta) (`a29dcb2`); **H2-H4**: la regla de la cola manual dejaba el contexto en `other` y marcas viejas ⇒ **retirada** (una pista añadida hereda el contexto). L1 `startedAt`, L2 usuario por id, F1 lectura fallida de la cola, HIP-2 pistas fusionadas ⇒ **hechos** (`a29dcb2`, `8531f58`, `6c099a3`). |
| re-cierre final | `4ff48f9..8531f58` | PASS las dos | Restos bajos anotados en `docs/improvements.md` §24. |

**M8 APROBADO por el owner el 2026-10-17** sobre `8d95bcf` (cierre en `docs/quality/milestones.md`).

**Estado del gate (2026-10-17):** el árbol que se entrega es `4ab9c6a` más documentación, revisado y auditado entero (el último commit, recarga de History y Home al abrirse, con su revisión). Medido: servidor 1680 (unitarias y arquitectura) e integración 825 sobre el código final, cliente 1264; migración `0023_listen` aplicada en la base de desarrollo; prueba rápida contra la api viva (escucha que no cuenta ⇒ `not_counted` sin escribir; hora sin zona ⇒ 422; historial y recently-played 200 vacíos).
