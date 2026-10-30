# M22 — Scrobbling, Now Playing y sincronizar «Me gusta»: inventario de discovery

Fecha: 2026-10-30 · Agente: product-discovery (read-only) · Origen: D-292.
Completo (no se quedó corto de turnos). El protocolo **no** se re-verifica aquí: D-292 lo pide como paso aparte; se cita
`docs/specifications/integrations/lastfm.md` (2026-09-12) y ADR-0012. Este agente no tiene búsqueda web: lo que se dice de
Spotify en §5 es conocimiento general **sin verificar** y está marcado así.

Abreviaturas: `M:` = `Melora UI-UX Design/Melora App.dc.html`, `D:` = `Melora App Desktop.dc.html`,
`OQ:` = `docs/discovery/open-questions.md`, `C:` = `MeloraClient/lib/`, `S:` = `MeloraServer/src/melora/`,
`MIG:` = `S:migrations/versions/`, `A12:` = `docs/decisions/0012-lastfm-integration.md`,
`A22:` = `docs/decisions/0022-listening-events-and-private-session.md`, `A33:` = `docs/decisions/0033-lastfm-link-architecture.md`.

---

## 1. Tabla de capacidades y clasificación

Alcance de M22 (`docs/implementation-plan.md:134`): scrobbling y loved; depende de M21, M18 y M10 (`:149`). Mixes = M23.
Clases: `clear`, `ambiguous`, `missing backend contract`, `future`.

| # | Capacidad | Evidencia | Clase |
|---|---|---|---|
| 1 | Criterio de escucha: > 30 s, la mitad o 4 min | OQ:3532-3538 (D-167) · S:playback/rules.py:46-56 · C:state/listen_accumulator.dart:205-216 · CHECK `ck_listen_counts` MIG:0023_listen.py:107 | clear |
| 2 | Tiempo sonado acumulado (un seek o una pausa no suman) | A12:146 · C:state/listen_accumulator.dart:167-175 | clear |
| 3 | Escucha enviada al cualificar, no al terminar | OQ:3579-3589 (D-174) · A22:46-51 · C:state/listen_accumulator.dart:214-215 | clear |
| 4 | Datos de `track.scrobble` disponibles: `started_at` = `timestamp`, `duration_ms`, título y artista del catálogo | A22:51, :93 · S:interfaces/http/routes/listens.py:73-80 · MIG:0006_catalog.py:189-197 · lastfm.md:124-125 | clear |
| 5 | Lo privado nunca llega al servidor, así que no se puede scrobblear | A22:58-63 · OQ:3571-3577 (D-173) · C:state/listen_accumulator.dart:224-228 | clear |
| 6 | Cola sin conexión del cliente (500, 30 días, borrada al cerrar sesión) | A22:54-57 · C:state/listen_outbox.dart:28, :31 | clear |
| 7 | Ventana 14 días de scrobble frente a 30 de ingesta: 14-30 días entra en historial, no se scrobblea | A12:184 · `docs/specifications/m8-library.md:55`, :287-288 | clear (estructura); valores en P4 |
| 8 | Sólo reproducciones posteriores a vincular, sin backfill | A12:165 | clear en la regla; ambiguous en el borde (P5) |
| 9 | Tabla `scrobble_outbox` (estados, FIFO, lotes de 50, lápidas, purga, métricas) | A12:150-156, :183-197 · grep `scrobble_outbox` en `MeloraServer/src`: 0 | missing backend contract |
| 10 | Encolar al registrar la escucha, en la misma transacción | S:interfaces/http/routes/listens.py:150-163 · ON CONFLICT S:playback/listen_store.py:36 (sólo `recorded` encolaría) | missing backend contract |
| 11 | Worker que envía a Last.fm | Patrón S:worker/lastfm_link_poll.py:54-58, :117-130 · S:worker/main.py:178-210, :250-255 | missing backend contract |
| 12 | El worker lee la `sk` y marca `auth_error` | MIG:0044_lastfm_link.py:155-159 (`SELECT (user_id, status), INSERT, DELETE`, «nunca la `sk` cifrada», «Sin UPDATE») | missing backend contract (C2, A1) |
| 13 | El worker lee artista, álbum y escucha | Sólo tiene `SELECT` en `track` y `track_recording` (MIG:0016_acquisition.py:375-376) · `listen` sólo para app (MIG:0023_listen.py:123) | missing backend contract |
| 14 | `track.scrobble`, `updateNowPlaying`, `love`, `unlove` en el cliente de Last.fm | S:providers/lastfm_client.py:4 («Sólo `auth.getToken` y `auth.getSession`»), :131-133 (`_call` no acepta `sk`) | missing backend contract |
| 15 | Clasificación de errores 29, 8/11/16, 26, 13, 4/10, 9 | A12:306-314 frente a S:providers/lastfm_client.py:50-53, :173-181 (C3) | missing backend contract |
| 16 | API Budget Manager (20/80, AIMD, equidad, breaker del 29) | A12:278-318 · A33:203 («de M22/M23») · grep `budget_?manager` en `src`: 0 | missing backend contract + ambiguous (A2) |
| 17 | Now Playing | A12:167 · OQ:445-446 · **sin evento de inicio** en el cliente: C:state/listen_accumulator.dart:229-238 | ambiguous — **bloqueante** (C1, P1) |
| 18 | Tratamiento del `timeout` de un lote (`unconfirmed`, sin reenvío) | A12:158-161, :507 («requiere confirmación explícita del owner») | ambiguous — **bloqueante** (P2) |
| 19 | Reintento manual y recuentos de `unconfirmed`/descartados en Ajustes | A12:161, :199 · **no existe en el HTML** | ambiguous — **bloqueante** (P3) |
| 20 | «Recently scrobbled» (3 filas con álbum) en la tarjeta | M:673-680, M:930 (`Recently scrobbled`), M:995 (`Scrobbles recientes`), M:1503 · OQ:1116 (UI-Q46 abierta) · C:features/lastfm/lastfm_screen.dart:8 (no se pinta hasta M22) · modelo C:domain/lastfm.dart:182-194 | ambiguous — **bloqueante** (P6) |
| 21 | Subtítulo «Melora sends every play to your profile.» / «Melora envía cada escucha a tu perfil.» | M:1495 · hoy C:ui/strings/app_strings.dart:1166 · `docs/specifications/m21-lastfm-link.md:266` (reservado a M22) | ambiguous (P10) |
| 22 | Ventajas «Automatic scrobbling» y «Your loved tracks in sync» encendidas; «Recommendations on Home» sigue atenuada | M:1496-1500 · C:features/lastfm/lastfm_screen.dart:307-315, :611, :648 · C:ui/strings/app_strings.dart:1240-1243 | clear para scrobbling; loved depende de P0; recomendaciones `future` (M23) |
| 23 | Fila de escritorio «Scrobble everything you play» | D:1188 · C:features/settings/desktop_settings_screen.dart:109 | clear (ya navega a la tarjeta; D-20) |
| 24 | Detectar revocación: error 9 ⇒ `auth_error`, parar y avisar sin borrar | A12:136, :423 · `m21-lastfm-link.md:59`, :267, :380 · evento `account.link_changed` S:worker/main.py:208 | missing backend contract en servidor; clear en la tarjeta |
| 25 | Melora → Last.fm: like ⇒ `track.love`, unlike ⇒ `track.unlove`, cola propia por usuario | OQ:454 · A12:203 · la ruta sólo escribe `track_like`: S:interfaces/http/routes/library.py:494, :517 | missing backend contract |
| 26 | Estado anti-bucles por `(user_id, identidad)` | OQ:458 · A12:235-239 | missing backend contract |
| 27 | Last.fm → Melora: sondeo incremental cada 60 min y diff completo semanal | A12:205-213, :222-231 | missing backend contract + ambiguous de alcance (P0) |
| 28 | Importación inicial en segundo plano con progreso | OQ:453, :459 · A12:211, :215-219, :258-263 · sin UI en HTML | missing backend contract + ambiguous de alcance (P0) |
| 29 | Resolver un loved que no está en catálogo: YouTube Music, matching, «Needs your pick», sin audio | OQ:456-457 · A12:241 · origen reservado S:matching/models.py:84-85 · tope ADR-0014 §3.3: grep `ytm_background_resolutions`, `loved_bulk`, `pending_resolution` en `src`: 0 | missing backend contract + ambiguous de alcance (P0) |
| 30 | El worker escribe y lee likes | `track_like` sólo para app (MIG:0027_library_saves.py:77) | missing backend contract |
| 31 | Botón «Sincronizar ahora», `POST …/loved/sync`, eventos `lastfm.loved_sync.*` | A12:210, :444, :448 · `docs/decisions/0009-realtime-and-client-sync.md:252-253` · sin UI en HTML | ambiguous (P0, P3) |
| 32 | Efectos de desvincular sobre outbox y cola de love: aviso, envío final, purga | A12:395 · OQ:610 · hoy sólo borra vínculo y pendiente: S:lastfm/link_store.py:328-336 | ambiguous (P9) |
| 33 | Borrar usuario purga outbox y cola; un lote en vuelo no reinserta | A12:400-404 · S:identity/user_deletion.py:98-99 | clear; falta tocar código |
| 34 | Reconciliación tras restaurar: purgar outbox de desvinculados | A12:452-460 | future (depende de la operación de restauración) |
| 35 | Caché y contabilidad de 50 MB para loved | A12:338-354 · OQ:595-600 | future si P0 deja fuera la dirección de entrada |
| 36 | Purgar todos los datos de Last.fm (administración) | A12:406 | future (M24b) |
| 37 | Atribución | OQ:602-606 (D-65) · C:features/lastfm/lastfm_screen.dart:319 | clear para M22 (filas locales ⇒ no se muestran datos de Last.fm, si P6 = A) |
| 38 | Doble scrobble por dos usuarios con la misma cuenta | Cerrado por OQ:4530-4531 (D-288.6) · MIG:0044_lastfm_link.py:83 | clear |
| 39 | Avisar de que borrar el historial no borra scrobbles (UI-Q61) | Sin objeto: el historial no se borra (OQ:3546-3549, D-169; OQ:3558-3564, D-171) | clear |

---

## 2. Lo que ya existe y se reutiliza

**Servidor**
- Ingesta idempotente: S:playback/listen_store.py:28-38 (`UNIQUE (user_id, client_listen_id)`), lote de 50 en una transacción
  (S:interfaces/http/routes/listens.py:51, :150). El resultado `recorded` es el punto natural para encolar.
- Bucle y turnos del worker: S:worker/lastfm_link_poll.py:117-130; apagado sin credenciales S:worker/main.py:188-191; aviso SSE desde el worker
  `build_link_announcer` (S:worker/main.py:208).
- Cliente firmado y cuidadoso con secretos: S:providers/lastfm_client.py:83-88, :131-149 (POST, sin URLs en logs), plazo total :40. Llamadas síncronas
  con `asyncio.to_thread` y límite de hilos (S:lastfm/link_service.py:3, :71, :305).
- Cifrado de campos: S:platform/field_encryption.py vía S:lastfm/link_service.py:38-44, :358-361, y referencia de la `sk` `_link_ref` (:444-445).
  **El worker ya tiene el llavero de `USER_SECRETS`** (S:worker/main.py:194-197): cifra `sk` y descifra tokens pendientes.
- `auth_error` ya existe en esquema y cliente (MIG:0044_lastfm_link.py:46; `m21-lastfm-link.md:267`); revincular lo sustituye (S:lastfm/link_store.py:81-83, :198).
- Resolución de M20: S:library/playlist_import_runner.py:11, :251 (`resolve_queued`), con espaciado (:59). Candidata para loved; `LOVED_SYNC` reservado.
- Catálogo: `track.title`, `primary_artist_id`, `duration_ms_canonical`, `merged_into_id` (MIG:0006_catalog.py:189-197, :212-217);
  `album_track` N a N, puede estar vacío (MIG:0006_catalog.py:230-247; S:interfaces/http/track_row.py:546-551); `track_artist` con roles (MIG:0006_catalog.py:249-269).
- Likes: `track_like (user_id, track_id, liked_at)`, un único punto de escritura (S:library/like_store.py:27-36; callers en routes/library.py:494, :517).
  Es decir, enganchar la cola de love toca **dos líneas de una sola ruta**.

**Cliente**
- Acumulador montado en las dos shells (C:features/shell/mobile_shell.dart:70, C:features/shell/desktop_shell.dart:164): ya conoce el primer `playing`
  (C:state/listen_accumulator.dart:199-201), que es donde nacería el aviso de Now Playing, y el estado privado (:141-147).
- Tarjeta, estados, `authError`, ventajas y `Powered by`: C:features/lastfm/lastfm_screen.dart. Hoja de desvincular: `m21-lastfm-link.md:277-280`.

**No existe:** outbox, cola de love, estado anti-bucles, gestor de presupuesto, endpoint de Now Playing, endpoint de «Recently scrobbled», permisos del worker.

---

## 3. Decisiones previas: qué aplican y dónde chocan

| Decisión | Aplica a M22 | Nota |
|---|---|---|
| D-43 (OQ:444-450) | **Núcleo** | Servidor envía; el cliente no habla con Last.fm; cola con backoff; idempotente |
| D-44 (OQ:452-459) | **Núcleo** | Bidireccional, importación, Needs your pick, anti-bucles. Alcance en P0 |
| D-66 (OQ:608-612) | Sí | Desvincular desactiva scrobbling y loved |
| D-67 (OQ:614-618) | Sí | A33:203 lo aplazó a M22/M23 |
| D-167, D-168, D-169 | Sí | Sin cambios |
| D-170, D-172-D-174 | Sí | Lo privado no sale del dispositivo; lo ya cualificado se queda |
| D-288.2 (OQ:4523-4524) | Sí | Fin de «Coming soon» y de ocultar «Recently scrobbled» |
| D-288.6 | Sí | Una cuenta por servidor |
| D-290 | No | Sólo vinculación |
| D-13, D-14, D-49 | No | M23. D-44 sí alimenta señales de M23 |
| ADR-0014 | Sólo §3.3 | Tope de YouTube Music, sólo si la dirección de entrada entra en M22 |

### Contradicciones y huecos entre documentos

- **C1 · Now Playing frente a ADR-0022 (bloqueante).** A12:167 y OQ:446 piden un aviso **al empezar**. A22:46 y C:state/listen_accumulator.dart:229-238 sólo emiten al
  cualificar. A22:77-79 afirma que los eventos crudos no los necesita «nada de M8, M22 ni M23 decidido», y es falso para este punto; `m8-library.md:572-573` sí lo dejó
  pendiente. Hay que enmendar A22 (P1).
- **C2 · Error 9 frente a los permisos del worker (bloqueante, técnica).** A33:134, `m21-lastfm-link.md:59` y A12:136 piden `auth_error` por el error 9 en la primera escritura.
  MIG:0044_lastfm_link.py:155-159 deja escrito que el worker no lee la `sk` ni cambia vínculos. M22 **revierte a propósito un invariante escrito**: requiere enmienda en ADR, no sólo un GRANT (A1).
- **C3 · Mapa de errores.** A12:312 trata 4/10 como fallo de **instancia** y A12:313 el 9 como de **usuario**, pero S:providers/lastfm_client.py:50-53 agrupa 4, 9 y 15 como `TOKEN_INVALID`.
  Además 29, 8, 11 y 16 caen todos en `UNAVAILABLE` (:173-181), y A12:308-309 les da reacciones opuestas. Sirve para vincular; no para escribir.
- **C4 · Clave de idempotencia.** A12:151 dice `(user_id, identidad_canónica, timestamp_utc)`; la escucha ya tiene `(user_id, client_listen_id)` (A22:52). Dos dispositivos con la misma
  pista en el mismo segundo colisionan con la primera (inocuo), y una fusión de pista (`merged_into_id`) cambia la identidad y la reabre. A decidir en ADR (A3).
- **C5 · D-43 frente a A12:160.** D-43 pide «cola de reintentos»; A12 no reenvía `unconfirmed`. Resuelve el conflicto con el protocolo, pero A12:507 lo deja pendiente del owner (P2).
- **C6 · Una sola puerta frente a dos procesos.** A12:91 exige un único gestor por instancia. Now Playing y love son interactivos (P1), y si salen de `api` mientras los scrobbles salen del `worker`,
  un token bucket en memoria no es central: el presupuesto o vive en PostgreSQL o todo sale por el worker (A2).
- **C7 · «Lo pendiente se entrega» al revincular.** A12:190 entrega lo pendiente si el usuario revincula dentro de la ventana, sin contemplar **otra cuenta** de Last.fm. El DM-9 lo permite
  (S:lastfm/link_store.py:64-65, :198): escuchas de la cuenta A acabarían en el perfil de B (P5).
- **C8 · Duración.** A12:146 pide «duración real»; el cliente envía la del catálogo (C:state/listen_accumulator.dart:24-25). Inocuo: es lo mismo que comprueba la regla, y A12:150 tiene `duration_s?` opcional.
- **C9 · Anti-bucles frente a likes anteriores a vincular.** A12:237 envía cuando `local_state != last_known_remote_state`. Si no se siembra el estado al vincular, **todos** los likes antiguos saldrían
  a Last.fm sin que nadie lo haya decidido; D-44 sólo habla de importar en el otro sentido (P7).
- **Sin contradicción (no reabrir):** 14 frente a 30 días (`m8-library.md:287-288`); `track_like` sin `UPDATE` no impide guardar otra fecha en el `INSERT`; `listen` sin `UPDATE` (A22:67) obliga a que el outbox
  sea tabla aparte, que es lo que dice A12:150.

---

## 4. Observado / inferido / desconocido

**Observado**
- En los HTML, scrobbling son **sólo textos**: M:930/M:995 (título de sección), M:1495 (subtítulo), M:1497 (ventaja), D:1188 (fila). Las filas de M:1503 son tres pistas fijas (`black`, `puppets`, `highway`) con `showAlbum`.
- «Sincronizar Me gusta» tiene **una sola huella**: la ventaja de M:1499 («Your loved tracks in sync» / «Tus favoritos sincronizados»). Sin pantalla, interruptor, progreso ni conflicto.
- **`Now playing` en M:911, M:920 y D:877 es la etiqueta del reproductor/cola, no el Now Playing de Last.fm.** No hay ninguna referencia visual a este último, tampoco en perfil.
- No hay ajustes de scrobbling en ningún HTML, y sin embargo A12:161, :199 y :395 necesitan una superficie.
- Escritorio no tiene tarjeta en el prototipo; el cliente ya usa la misma pantalla en las dos plataformas.
- `POST /me/listens` usa sesión (S:interfaces/http/routes/listens.py:127); los likes `LIBRARY_MANAGE_OWN` (routes/library.py:505).
- Sólo cuentan pistas con asset (C:state/listen_accumulator.dart:181), y el servidor rechaza pistas fusionadas u ocultas (S:interfaces/http/listen_visibility.py:30-33).
- El grep de permisos se hizo sobre `MIG:` buscando `worker_role` (8 ficheros); no se comprobaron `ALTER DEFAULT PRIVILEGES` fuera de ellos.

**Inferido**
- `track_recording` podría aportar `mbid[i]` opcional; no se ha mirado su contenido. No hace falta para scrobblear.
- La fila de «Recently scrobbled» en M:677 reutiliza `TrackRow`, así que sería reproducible: apunta a filas locales, no a nombres de Last.fm.
- Un lote de hasta 50 no debería mantener transacción abierta mientras llama a Last.fm, como sí hace el vínculo (S:lastfm/link_store.py:111-116, S:lastfm/link_store.py:343-346): de ahí el estado `sending` de A12:152.
- El orden de envío entre dispositivos sin conexión no será estrictamente cronológico; A12:153 pide FIFO, no dice por qué columna.

**Desconocido**
- Si `track.title` contiene ya calificadores («Remastered») o `version_label` los lleva aparte de forma que Last.fm no case el nombre (MIG:0006_catalog.py:189, :207). Medir sobre las 13 pistas reales.
- Si los POST de escritura se comportan igual por HTTPS (A12:71; lastfm.md:415): primera prueba real. Requiere el paso de verificación de D-292.
- Umbrales de los códigos 3, 4 y 5 y caducidad de Now Playing (A12:163, :167): `[NO VERIFICADO]`.
- En qué proceso corre hoy el bucle de M20 (`run_forever`, S:library/playlist_import_runner.py:90): el grep sobre `interfaces/http/app.py`, `worker/main.py`, `realtime/lifecycle.py` y `entrypoints/` no lo encontró. Si la loved reutiliza ese motor, hay que localizarlo.

---

## 5. Preguntas de producto para el owner

Regla del proyecto: primero Spotify, luego otras apps. **Sin búsquedas web en este encargo.** Lo dicho de Spotify es conocimiento general sin verificar: en Spotify la conexión con
Last.fm la gestiona Last.fm; no existe un equivalente de «sincronizar Me gusta» oficial, y la sesión privada no scrobblea. Debe contrastarse. Lo demás son soluciones propias, dichas como tales.

**P0 · BLOQUEANTE (alcance) — ¿M22 incluye traer los Me gusta desde Last.fm?**
Lo especificado para esa dirección es lo más caro de M22: sondeo, diff semanal, importación con progreso, `pending_resolution`, tope de YouTube Music, Needs your pick; nada de ello existe (tabla #27-#31).
- A) Todo en M22 (D-44 tal cual).
- B) Dividir: **M22** = scrobbling, Now Playing y Melora → Last.fm (like ⇒ love); **M22b** = Last.fm → Melora, importación y diff.
- C) Sin Me gusta en M22.
- **Recomendación: B.** Una pieza visible antes y más barata; D-44 no se abandona, se escalona. El perk «Your loved tracks in sync» sigue «Coming soon» hasta M22b, porque con un solo sentido no estaría «in sync».

**P1 · BLOQUEANTE (contrato de cliente) — ¿Cómo sabe el servidor que ha empezado una canción para Now Playing?**
- A) Aviso nuevo del cliente al primer `playing` real, una vez por reproducción, sin reintentos ni cola y **nunca** si la sesión privada está activa. Enmienda A22.
- B) Deducirlo del *ticket* de audio. Descartable: un ticket no es una reproducción, y el servidor no conoce la sesión privada (A22:58-63), así que **filtraría lo privado**.
- C) Sin Now Playing en M22.
- **Recomendación: A.** Es lo único compatible con D-43 y D-170. Corolario a aceptar: si se activa la sesión privada **después** del aviso, ya no se puede retirar (mismo criterio que D-174); no hay envíos al pausar, conforme a A12:167.

**P2 · BLOQUEANTE (datos) — Si Last.fm no responde tras recibir un lote, ¿se reenvía?** (A12:507)
- A) No reenviar (`unconfirmed`): puede perderse un scrobble, nunca se duplica.
- B) Reenviar: nunca se pierde; un duplicado no se puede borrar por API (A12:160).
- **Recomendación: A.** El historial de Melora no se ve afectado, y un perfil público sucio es irreparable.

**P3 · BLOQUEANTE (visual) — ¿Dónde se ve el estado del scrobbling?** Sin diseño, y el owner exige fidelidad 1:1 (tabla #19).
- A) Una línea en la propia tarjeta, sólo cuando hay algo que atender («3 scrobbles sin confirmar · Reintentar», «N descartados»), con el reintento avisando de que podría duplicar.
- B) Subpantalla «Estado del scrobbling».
- C) Nada visible (contradice A12:199 y `ui-feedback.md`, punto 3).
- **Recomendación: A.** Mismo criterio que D-288.1; se enseña como desviación.

**P4 · BLOQUEANTE (datos) — Valores: ventana 14 días, lápidas 14 días, 10 intentos** (A12:175-179, :512).
Fijan cuánto dura una caída o una sesión revocada antes de perder scrobbles.
- A) Aceptar. B) Ventana mayor, hasta 30 (lo que admite la ingesta), a riesgo del código 3, cuyo umbral no está publicado.
- **Recomendación: A**, como ajuste de configuración, y revisar si se observa el código 3 (A12:528).

**P5 · BLOQUEANTE (datos) — Bordes de «sólo tras vincular».**
1. Escucha **empezada antes** de vincular que llega después (cola sin conexión): recomendación, **no** se scrobblea (`started_at >= linked_at`; A12:165).
2. Sesión revocada, y revincula con **otra** cuenta (C7): recomendación, descartar lo pendiente; con la **misma** cuenta, entregarlo (A12:190).
3. Sin vínculo: no se encola nada (A12:395).

**P6 · BLOQUEANTE (datos y UI) — ¿De dónde sale «Recently scrobbled»?** (UI-Q46)
- A) De Melora: últimas 3 escuchas entregadas, con `TrackRow` reproducible como en M:677; oculta si no hay ninguna.
- B) De `user.getRecentTracks`: incluye lo escuchado fuera de Melora, pero no es reproducible, gasta presupuesto y es dato de Last.fm con atribución; además, A12:355 prohíbe persistirlo.
- **Recomendación: A.** Coste cero y honesto con el título.

**P7 · BLOQUEANTE (datos públicos) — Los Me gusta anteriores a vincular, ¿se envían a Last.fm?** (C9)
- A) No, sólo los cambios posteriores; simétrico con «sin backfill» (A12:165).
- B) Todos una vez, en segundo plano.
- C) Preguntar al vincular.
- **Recomendación: A** (solución propia). Escribir cientos de loved en un perfil público sin pedirlo es difícil de deshacer. Si el owner quiere B/C, se reabre el presupuesto P1.

**P8 · No bloqueante, sólo si P0 = A — Fecha de un Me gusta importado.** Recomendación: la de Last.fm (`uts`), para no enterrar la lista Liked bajo la importación; se puede en el `INSERT`.

**P9 · No bloqueante — Desvincular con scrobbles pendientes** (A12:395).
- A) Como dice el ADR: recuento en la hoja y «envío final» opcional.
- B) Solo recuento y se descartan: más simple; normalmente será 0.
- **Recomendación: B**, con enmienda de A12; un envío final añade un estado a una hoja que casi nunca lo necesita.

**P10 · No bloqueante — Texto vinculado.** «Melora sends every play» no es literal (saltadas, privadas).
- A) Texto del prototipo (M:1495). B) «Melora sends what you listen to your profile.»
- **Recomendación: A**, por la fidelidad 1:1; el criterio de lo que cuenta ya es público en Last.fm.

**P11 · No bloqueante — ¿Interruptor para pausar scrobbling sin desvincular?** No está en el prototipo.
- A) No: la pausa es la sesión privada; desvincular para parar. B) Interruptor en la tarjeta.
- **Recomendación: A.** Sin diseño ni necesidad probada; va a `improvements.md`.

**P12 · No bloqueante — ¿Qué nombres se envían?** Recomendación: título tal como se ve en Melora, **artista principal** (`primary_artist_id`) y el álbum que muestra la fila (S:interfaces/http/track_row.py:546-551), o sin álbum si no tiene; no se usan correcciones de Now Playing (A12:167). Revisar tras medir el punto desconocido de §4.

**P13 · No bloqueante — Un Me gusta en sesión privada, ¿se envía a Last.fm?** D-170 cubre historial y recomendaciones, no likes. Recomendación: sí, es un acto explícito y ya se guarda en Melora.

---

## 6. Decisiones técnicas para el arquitecto (no son del owner)

- **A1 · Acceso a la `sk`.** Opciones: a) `GRANT SELECT (session_key_ciphertext, session_key_key_version)` y `UPDATE (status, status_changed_at)` a `melora_worker` en la 0045; b) funciones `SECURITY DEFINER`, como 0036/0037; c) enviar desde `api`, cuyo rol ya tiene todo (MIG:0044_lastfm_link.py:153).
  Orientación: a), porque el worker **ya tiene la clave** (§2) e inserta `sk` cifradas, así que no amplía su capacidad real; c) sirve para lo interactivo pero no para un outbox que debe seguir cuando `api` reinicia. Sea cual sea, se **enmienda A33** y el comentario de la 0044 deja de ser cierto (la 0044 es inmutable; lo dice la 0045).
- **A2 · Presupuesto.** Cuánto del gestor de A12 §7 entra en M22, y si vive en PostgreSQL o todo sale por el worker (C6). Now Playing por el worker añade latencia de turno (hoy 5 s: S:worker/lastfm_link_poll.py:31).
- **A3 · Identidad del outbox.** Clave `listen.id` frente a la de A12:151 (C4). Con el outbox creado sólo en `recorded`, las lápidas pierden parte de su motivo (A12:183). Se conservan artista y título como copia, porque la `listen` no los lleva.
- **A4 · Frontera de módulos.** `playback` no importa otros módulos (A22:64-66); quién encola ¿la ruta, como `listen_visibility`? Lo mismo para `library` y la cola de love (S:library/like_store.py:8).
- **A5 · Mapa de errores** del cliente (C3) y método `_call` con `sk`, sin registrar ni exponer nada.

## 7. Pasos de proceso que M22 arrastra

- Verificar el protocolo de scrobbling (D-292) antes de aclarar con el owner; incluye POST por HTTPS (A12:71), arrays `artist[i]` en la firma y comportamiento real de `ignored`.
- Migración **0045** (siguiente libre; la 0044 es inmutable), con su batería de integración completa.
- Nuevas tablas con `app_user`: `TRUNCATE` de `tests/integration/test_owner_bootstrap.py` y `USER_SCOPED_TABLES` (S:data/user_scoped_tables.py). Tablas por `user_id` y **no** colgadas de `lastfm_link`: `DM-9` borra esa fila al revincular (S:lastfm/link_store.py:81-83).
- Enmiendas: A22 (evento de inicio), A33 (permisos del worker), A12 (valores aceptados, P9 si procede). Si M22 se divide, actualizar `docs/implementation-plan.md:134`.
- Tocar `S:identity/user_deletion.py:98-99` y `unlink` (S:lastfm/link_store.py:328-336) para que purguen outbox y cola.
- Actualizar el comentario de cabecera de `S:providers/lastfm_client.py:4` y la lista de A-L si cambia.
- Regresión obligatoria: la `sk` no aparece en logs ni errores (A12:410). `ui-feedback-guide.md` antes de tocar la tarjeta.
