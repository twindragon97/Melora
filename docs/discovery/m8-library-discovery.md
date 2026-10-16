# M8 — Biblioteca privada: discovery

Fecha: 2026-10-16. Autor: `product-discovery` (Opus 5.5). Sin código.
Convención: **O** = observado (con cita) · **I** = inferido · **?** = desconocido.
Bloqueante = cambia navegación, datos, permisos o comportamiento.

---

## 1. Qué es M8 según el plan, y qué no

**O.** `docs/implementation-plan.md` §6 (L120-122) define M8 solo por su título,
«Biblioteca privada», con dependencia de M6. **No existe especificación de M8**
(grep `\bM8\b` en `docs/`: solo cinco menciones de paso). Las menciones que sí
dan pistas de alcance:

| Fuente | Qué atribuye a M8 |
|---|---|
| `implementation-plan.md` §8.3 + D-141 | Retirar la entrada **Catalogue** de la Biblioteca «cuando M8 traiga la biblioteca real» |
| `m6-catalog.md` L88-89 | «No es biblioteca privada. M8. No hay likes, ni guardados, ni follows, ni historial» |
| `m6-catalog.md` §6.5 (L370-378) | Rehacer los modelos de dominio del cliente (`isFollowedByUser`, `isSavedByUser`, `isLiked` dentro del objeto de catálogo → `user_state`) «cuando esos campos tengan por fin un productor real» |
| D-99 (open-questions L1277) | «Top tracks» sin fuente: «ni reproducciones propias (M8)» → M8 traería las reproducciones propias |

**O. Lo que el plan saca de M8 explícitamente:**

- **M9 Playlists** (crear, renombrar, borrar, añadir/quitar, reordenar, descripción: D-10; pestaña Playlists en escritorio: D-21; índice de playlists: D-18).
- **M10 Likes, álbumes guardados, follows** (D-38, D-18 «Guardar álbum», D-12). D-99 confirma: «M10 para follow y álbumes guardados».
- M22 (loved de Last.fm → likes, D-44), M23 (mixes), M13+ (descargas).

**I. Consecuencia, y es el hallazgo principal:** si se restan M9 y M10, a M8 le
queda poco contenido propio. Todas las filas del hub salvo **History** son de
M9/M10. Lo que queda candidato a M8:

1. El **módulo Library del servidor** (ADR-0003 módulo 6) como cimiento: tabla(s), API de módulo, composición de `user_state` en las filas (ADR-0011 §8, §10.4), contadores del hub, `recently added` agregado.
2. **History** (historial privado de escucha). Pero ADR-0003 lo coloca en el **módulo 9, Playback & History**, no en Library (L76). Y no existe ingesta de eventos de reproducción (§4).
3. El hub móvil y la pantalla de escritorio conectados a datos reales (vacíos hasta M9/M10).
4. La retirada de Catalogue (D-141).
5. El rehacer de modelos del cliente (§6.5 de M6).

Esto es la **pregunta P1** (bloqueante).

---

## 2. Inventario de lo que la UI de Biblioteca implica

Fuentes: `Melora App.dc.html` (M) y `Melora App Desktop.dc.html` (D); capacidades de `feature-matrix.md` §H.

| # | Elemento | Plataforma | Observado (cita) | Clasificación | Milestone natural |
|---|---|---|---|---|---|
| L1 | Título «Your library» + «Only yours» | M+D | M:L399-400; D:L548-549 (CAP-068) | `clear` (D-03) | M8 |
| L2 | Hub de 5 filas: Liked songs (n songs), History («Last 30 days»), Your playlists (3), Albums (186), Artists (92) | M | M:L402-413, L1457-1463 (CAP-061) | `clear` en forma (D-18: cada fila abre un índice; D-03: contadores del usuario) | M8 el hub; contenido M9/M10 |
| L3 | Contadores por fila | M | M:L1458-1462; «186» = total del servidor (M:L1465) | `clear` (D-03: del usuario; el 186 no aplica) / `missing backend contract` (no hay endpoint de contadores) | M8 |
| L4 | «Last 30 days» como subtítulo de History | M | M:L1459 | `ambiguous`: ¿retención de 30 días, ventana de visualización o solo texto? → P4 | M8 si History entra |
| L5 | «Recently added», rejilla 2×2 de álbumes | M | M:L414-425, L1464 (CAP-066) | `clear` en semántica (D-18, D-47: lo que **este usuario** añadió a **su** biblioteca) / `missing backend contract` | Contenido viene de M9/M10 → P3 |
| L6 | Pestañas Albums / Artists / Liked songs / History | D | D:L551-555, L1092, L1178-1182 | `clear` + D-21 añade **Playlists** | M8 shell; contenido M9/M10 |
| L7 | Albums y Artists en grid (artistas circulares con «n albums») | D | D:L557-572, L1093-1095 | `clear` (D-18: álbumes guardados explícitos; D-12: artistas seguidos) — no derivados → P5 confirma | M10 |
| L8 | Liked songs como lista + vacío «No liked songs yet» / «Discover music» | M+D | M:L1189-1193, L429-458; D:L1096-1097 (CAP-062) | `missing backend contract`; semántica `clear` (D-38: like sin audio, marcar pendiente) | M10 |
| L9 | History agrupada Today / Yesterday / Earlier this week | M+D | M:L1194-1201; D:L1098-1102 (CAP-063) | `missing backend contract`; agrupación local vs UTC `ambiguous` (T4) | M8 o slice propio → P2 |
| L10 | Índices Playlists/Álbumes/Artistas con orden | M | No están en el prototipo (CAP-067 `unsupported/unknown`); los pide D-18 | `clear` por decisión (orden: recientes, alfabético, «por artista cuando tenga sentido») | M8 (álbumes/artistas vacíos) o M9/M10 |
| L11 | Ordenar/filtrar biblioteca | M+D | No detectado en prototipos (CAP-120); exigido por D-18 y D-21 («buscar, ordenar y navegar») | `clear` por decisión; diseño visual `ambiguous` (el cliente ya lo resolvió con chips, ver §4) | M8/M9 |
| L12 | Quitar de la biblioteca / borrar | — | No detectado (CAP-122, UI-Q56 no bloqueante). D-18 sí decide «Quitar de biblioteca» para álbumes | `clear` para álbum (M10); borrar asset `future` (UI-Q56) | M10 |
| L13 | Borrar historial | — | No está en prototipos; el cliente tiene `clearHistory()` (`library_controller.dart` L233) | `ambiguous` → P6 | M8 si History entra |
| L14 | Mensajes de privacidad «Only you can see this», «Your playlists are private» | M+D | M:L160, L400, L930, L1356; D:L137, L549 (CAP-068) | `clear` (D-03, D-46) | transversal |
| L15 | «Your plays» y «Added» en la ficha del panel Now playing | D | D:L688-695, L1197-1202 (CAP-089) | `missing backend contract`; «Added» = cuándo **lo añadió el usuario** (D-47) | Depende de History (plays) y de M10 (added) |
| L16 | «Recently played» de Home | M+D | Cliente `home_screen.dart` L145 lee `library.history` (mock) | `missing backend contract`; misma fuente que History | Igual que History |
| L17 | Entrada **Catalogue** (artista → álbum → pistas) | M+D (solo cliente) | No está en el prototipo; desviación autorizada (`library_hub_screen.dart` L154-164; `desktop_library_screen.dart` L95) | `clear` que se retira (D-141); **cuándo** es `ambiguous` → P7 | M8 |
| L18 | «Downloaded» como filtro / sección de lo que pedí | — | No existe en prototipos ni en decisiones | `unsupported/unknown` → P3 | — |

---

## 3. Decisiones ya tomadas que aplican (citar, no rediscutir)

| D-NN / ADR | Qué fija para M8 |
|---|---|
| **D-03** | «Your Library» es **exclusivamente** privada. Estar en la pool no añade nada a la biblioteca de nadie. Contadores del usuario |
| **D-18** | Hub móvil abre **índices** (Playlists, Álbumes, Artistas), con orden recientes/alfabético/por artista. Álbumes se guardan **explícitamente**; un like no guarda el álbum. «Recently added» = lo que el usuario añadió hace poco |
| **D-21** | Escritorio: pestaña **Playlists** en Your Library; mismos datos que el sidebar |
| **D-47** | «Recently added», «Just Landed», «Added 3 days ago» son **personales**; nunca lo último descargado en la instancia |
| **D-12, D-38, D-10** | Follows, likes (sin descarga automática), playlists: privados, y son **M10/M9** |
| **D-43** | El cliente envía eventos de reproducción al servidor para mantener **historial privado**, now playing y scrobbles; el servidor decide qué cuenta |
| **D-45, D-46** | Atribución de descargas ≠ historial de escucha; ver la atribución no da acceso al historial. Nadie ve el historial de otro → **restricción**: el historial no aparece en ninguna vista de admin |
| **D-82.3, D-83.5, ADR-0011 §10.4** | `available` ≠ «en mi biblioteca». Pertenencia viaja **solo** en `user_state {is_liked, in_library, added_at}`, objeto hermano, compuesto por la capa de API |
| **ADR-0005 §16.3** | **El lote/descarga nunca escribe en Library**; pedir algo no lo pone en «recently added». «Descargado» y «en mi biblioteca» no son sinónimos en la UI. Quitar de la biblioteca no borra el asset |
| **ADR-0003** módulos 6 y 9 | Library posee likes, guardados, follows, playlists, recently added. Playback & History posee eventos, historial y outbox de scrobbles |
| **ADR-0011 §3** (L83) | Paginación por cursor opaco, citando expresamente historial y biblioteca |
| **D-141** | Catalogue se retira cuando M8 traiga la biblioteca real |
| **D-100** | Los mocks del cliente mueren pantalla a pantalla |
| Regla `look-at-spotify-first.md` | Qué cuenta como escucha: Spotify cuenta un stream a los **30 s**; Last.fm: pista > 30 s y reproducida la mitad o 4 min (documentado en la regla, con procedencia) |

---

## 4. Qué existe hoy y M8 puede reutilizar

### Cliente (`MeloraClient/lib`) — **todo mock**

- **O.** `state/library_controller.dart`: `LibraryState` con `likedTrackIds`, `playlists`, `savedAlbumIds`, `followedArtistIds`, `history`, `recentlyAdded`, sembrado desde `mock/mock_library.dart`. Mutadores locales (toggleLike, CRUD de playlist, toggleSavedAlbum, toggleFollowedArtist, `clearHistory`, `saveMixAsPlaylist`), `historyGroupedByDay()` **por día UTC** (L265-284), contadores del usuario (L286-291).
- **O.** `domain/library.dart`: `LibraryItemKind {track, album, artist, playlist}`, `LibraryItemRef`, `HistoryEntry {trackId, playedAt}`, `RecentlyAddedEntry {item, addedAt}`.
- **O.** `features/library/library_hub_screen.dart` (móvil): las 5 filas del prototipo + fila **Catalogue** (L154-164, comentario aún dice «M7 la sustituye», desfasado tras D-141) + «Recently added» o estado vacío.
- **O.** `features/library/desktop_library_screen.dart`: pestañas `playlists, albums, artists, liked, history` (D-21 aplicado), acceso a Catalogue (L95), orden.
- **O.** `features/library/library_index_screens.dart`: índices móviles con `LibrarySort {recent, alphabetical}` — falta «por artista» de D-18.
- **O.** Home (`home_screen.dart` L145, L150) consume `library.history` para «Recently played» y «Because you played».
- **O.** El cliente **no envía ningún evento de reproducción** al servidor (no hay endpoint que lo reciba, ver abajo). **I.** Por tanto History en M8 es una slice completa: ingesta + almacenamiento + lectura, no solo una pantalla.

### Servidor (`MeloraServer/src/melora`)

- **O.** `data/user_scoped_tables.py`: las únicas tablas por usuario son `session`, `user_permission_grant`, `job_requester` (M13, atribución de descarga) y `recent_search` (M7, D-148). **No hay** tablas de likes, guardados, follows, playlists, biblioteca ni historial.
- **O.** `job_requester` es hoy la **única relación usuario↔pista** del servidor, y por ADR-0005 §16.3 y D-45 **no es** biblioteca ni historial.
- **O.** `interfaces/http/track_row.py` L369-371 ya emite `user_state: {is_liked: false, in_library: false, added_at: null}` fijo («sin biblioteca privada en M6»). El hueco del contrato está puesto; falta el productor.
- **O.** Rutas existentes: catálogo (`/artists`, `/artists/{id}`, `/albums/{id}`), búsqueda, `/me/downloads`, `/me/recent-searches`, `/me/sessions`, media/tickets, matching, external pages. **Ninguna** de biblioteca, historial ni eventos de reproducción.
- **I. Plantilla reutilizable:** `recent_search` (tabla por usuario + registro + `/me/...`) es el patrón más cercano para `play_event`/historial.

---

## 5. Preguntas de producto para el owner

Las de Spotify marcadas **«conocimiento general, a verificar»** no tienen fuente
consultada en esta sesión; hay que citarlas antes de decidir (regla
`look-at-spotify-first.md`).

### P1 · ¿Qué es M8? — **BLOQUEANTE (alcance, plan)**
- **Por qué importa.** Con M9 y M10 fuera, M8 no tiene definido su contenido. Sin esto no se puede escribir la especificación ni el Owner Test Package (un milestone con biblioteca vacía no se puede probar viendo nada).
- **Spotify.** No aplica (es una decisión de plan).
- **Opciones.**
  - (a) **Cimiento + History**: módulo Library, `user_state` real, contadores, hub/escritorio sobre datos reales, modelos del cliente rehechos, **y** historial de escucha (ingesta de eventos, lista agrupada, «Recently played» de Home). Prueba del owner: reproducir y ver su historial.
  - (b) **Fusionar M8 en M10**: likes/guardados/follows llegan con el cimiento; M8 desaparece del plan.
  - (c) **Solo cimiento**, History como slice propio después de M10.
- **Recomendación: (a).** History es lo único del hub que no depende de M9/M10, tiene ya su productor natural (la reproducción de M17/M18), da al owner algo visible que probar y alimenta Home, «Your plays» y luego el scrobbling de M22. Exige añadir **M17/M18** a las dependencias de M8 (hoy solo M6) y anotar que History vive en el módulo 9, no en Library.

### P2 · Si History entra: ¿qué cuenta como una escucha? — **BLOQUEANTE (datos)**
- **Por qué importa.** Define qué evento se guarda y cuándo; condiciona M22 (scrobble).
- **Spotify / Last.fm.** Documentado en `.claude/rules/look-at-spotify-first.md`: Spotify cuenta un stream a los 30 s; Last.fm: pista > 30 s y reproducida la mitad o 4 min. Si el historial de Spotify («Recently played») usa ese mismo umbral: **a investigar**.
- **Opciones.** (a) Umbral 30 s para el historial; (b) cualquier inicio de reproducción; (c) guardar eventos crudos (inicio/progreso/fin) y derivar historial y scrobble con reglas distintas en el servidor.
- **Recomendación: (c) almacenamiento, (a) visualización.** D-43 ya dice que el servidor decide; guardar el evento y derivar evita rehacer el modelo en M22.

### P3 · ¿Pedir una descarga mete la pista en «mi biblioteca»? — **BLOQUEANTE (datos), ya decidido en ADR: confirmar**
- **Por qué importa.** Es la única relación usuario↔pista que existe hoy. Si contara, «Recently added» tendría contenido en M8; si no, el hub sale vacío hasta M9/M10.
- **Ya decidido:** ADR-0005 §16.3 — la descarga **nunca** escribe en Library ni aparece en «recently added»; «descargado» ≠ «en mi biblioteca». D-03 y ADR-0011 §10.4 van en la misma línea.
- **Spotify.** Sin análogo limpio: en Spotify «descargar» es copia offline de algo ya guardado, no adquisición para el servidor. **No forzar la analogía.** Si existe filtro «Downloaded» en la biblioteca de Spotify: conocimiento general, a verificar.
- **Opciones.** (a) Confirmar ADR-0005 §16.3: no entra; (b) añadir una sección aparte «Tus descargas» (no biblioteca) basada en `job_requester`; (c) revertir el ADR.
- **Recomendación: (a).** Coherente con todo lo decidido. (b) sería alcance nuevo sin diseño; `/me/downloads` ya cubre «lo que pedí».

### P4 · Retención y ventana de History («Last 30 days») — **BLOQUEANTE (datos, privacidad)**
- **Por qué importa.** Decide si el servidor borra escuchas antiguas (privacidad, tamaño) o solo filtra la vista; Last.fm/mixes (D-13) usan historial largo.
- **Spotify.** Retención y alcance del «Recently played»: **a investigar**.
- **Opciones.** (a) Guardar indefinidamente, mostrar 30 días; (b) guardar 30 días y purgar; (c) guardar indefinidamente y mostrar todo con paginación; el subtítulo pasa a ser otro.
- **Recomendación: (a)**, a falta de verificar Spotify. Mantiene el texto del prototipo y no destruye señal para personalización.

### P5 · Albums y Artists de la biblioteca: ¿guardados o derivados? — confirmación, no bloqueante
- **Ya decidido:** D-18 (álbumes guardados explícitamente; un like no guarda el álbum) y D-12 (artistas seguidos). Por tanto **no derivados** de likes, historial ni descargas.
- **Spotify.** Biblioteca = playlists, Liked Songs, álbumes guardados, artistas seguidos (conocimiento general, a verificar).
- **Recomendación:** confirmar D-18/D-12 y que, en M8, las pestañas/filas Albums y Artists muestran **vacío real** hasta M10 (o se ocultan → P8).

### P6 · ¿Se puede borrar el historial? — **BLOQUEANTE si History entra (comportamiento, datos)**
- **Por qué importa.** El cliente ya tiene `clearHistory()` pero ningún prototipo lo muestra. Afecta al modelo (borrado lógico vs físico) y a M22 (¿se des-scrobblea? no se puede en Last.fm).
- **Spotify.** Si permite borrar «Recently played»: **a investigar**.
- **Opciones.** (a) Sin borrado en v1; (b) borrar todo; (c) borrar entradas sueltas; (d) pausar historial.
- **Recomendación:** (a) en M8 y retirar el `clearHistory` del mock, salvo que Spotify lo ofrezca; entonces (b).

### P7 · ¿Cuándo se retira Catalogue? — **BLOQUEANTE (navegación)**
- **Por qué importa.** D-141 lo ata a M8, pero si M8 sale con biblioteca vacía (sin likes hasta M10), retirarlo deja la búsqueda como único modo de ver el servidor — el mismo motivo por el que D-141 lo mantuvo.
- **Spotify.** No aplica (desviación propia de Melora).
- **Opciones.** (a) Retirar en M8 igualmente; (b) mantener hasta M10; (c) moverlo a Administración (D-20) como herramienta, fuera de la biblioteca privada.
- **Recomendación: (b)** si se elige P1(a)/(c); con P1(b) se retira en ese mismo milestone.

### P8 · ¿Qué muestran en M8 las filas y pestañas cuyo contenido llega en M9/M10? — **BLOQUEANTE (navegación)**
- **Por qué importa.** Regla del plan §8 («controles de una feature que aún no existe»: visibles pero deshabilitados, sin simular).
- **Opciones.** (a) Visibles con contador 0 y estado vacío real; (b) visibles deshabilitadas; (c) ocultas hasta su milestone; (d) mantener el mock en esas filas (D-100).
- **Recomendación: (a)** para Liked/Albums/Artists/Playlists: el vacío es verdad y el diseño ya tiene estado vacío (CAP-062). Descartar (d): mezclar mock y datos reales en la misma pantalla es lo que D-99 evitó.

### P9 · «Recently added» en M8 — no bloqueante si P1 y P3 se resuelven como se recomienda
- Con P3(a) y sin M9/M10, siempre vacío. **Recomendación:** estado vacío actual del hub; su productor llega en M9/M10.

---

## 6. Preguntas técnicas abiertas

- **T1.** History cruza módulos: el hub (Library, módulo 6) lee de Playback & History (módulo 9). Confirmar en la especificación que la composición la hace la capa de API, como ADR-0011 §8 hace con `user_state`.
- **T2.** Contrato de ingesta de eventos de reproducción (D-43): forma, idempotencia (clave por sesión de reproducción), qué emite el cliente desde el controlador de M17/M18 y cuándo. Hoy no existe nada.
- **T3.** Tablas nuevas por usuario deben entrar en `user_scoped_tables.py` **y** en el `TRUNCATE` de `tests/integration/test_owner_bootstrap.py` (`.claude/rules/server.md`; `recent_search` es la plantilla). También en el borrado de usuario (D-24) y en las purgas idempotentes de la frontera 13 de ADR-0003.
- **T4.** Agrupación Today/Yesterday: el mock agrupa por **día UTC** (`library_controller.dart` L265-284); el prototipo implica **hora local**. ¿Agrupa el cliente con su zona horaria o el servidor con una zona del usuario?
- **T5.** Paginación por cursor (ADR-0011 §3) para historial; tamaño de página y orden estable con eventos concurrentes.
- **T6.** Rehacer los modelos del cliente (`m6-catalog.md` §6.5): sacar `isLiked`/`isSavedByUser`/`isFollowedByUser` del objeto de catálogo a `user_state`. ¿Pieza de M8 aunque M10 sea quien los rellene?
- **T7.** `LibrarySort` solo tiene `recent` y `alphabetical`; D-18 pide también «por artista cuando tenga sentido» (álbumes).
- **T8.** «Your plays» (CAP-089) y «Recently played»/«Because you played» de Home dependen del historial: ¿se conectan en M8 o se quedan en mock/ocultos?
- **T9.** El comentario de `library_hub_screen.dart` L154-157 sobre Catalogue está desfasado tras D-141 (dice que M7 lo sustituye).
- **T10.** Privacidad del historial frente a admin: verificar en la especificación que ningún endpoint `/admin/*` lo expone (D-45, D-46), y si la auditoría de M5b registra algo de él (no debería).
