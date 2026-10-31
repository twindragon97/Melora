# M23 — Personalización y mixes: inventario de discovery

Fecha: 2026-10-31 · Agente: product-discovery (read-only) · Origen: encargo del orquestador; `docs/implementation-plan.md:135`.
Completo en las cinco prioridades (no se quedó corto de turnos). Sólo lectura de código: **nada se ha ejecutado**. Este agente
no tiene búsqueda web: lo que se dice de Spotify es conocimiento general **sin verificar** y debe investigarse antes de decidir
(`.claude/rules/look-at-spotify-first.md`). Los métodos de Last.fm tampoco se re-verifican aquí (mismo paso aparte que D-292).

Marcas: **[O]** observado en un fichero · **[I]** inferido · **[?]** desconocido. **Bloqueante** = cambia navegación, datos,
permisos o comportamiento.

Abreviaturas: `M:` = `Melora UI-UX Design/Melora App.dc.html`, `D:` = `Melora App Desktop.dc.html`,
`OQ:` = `docs/discovery/open-questions.md`, `C:` = `MeloraClient/lib/`, `S:` = `MeloraServer/src/melora/`,
`A14:` = `docs/decisions/0014-personalization-and-mix-generation.md`, `S22:` = `docs/specifications/m22-scrobbling.md`.

---

## 1. Tabla de capacidades y clasificación

Clases: `clear`, `ambiguous`, `missing backend contract`, `future`, `unsupported/unknown`.

| # | Capacidad | Evidencia | Clase |
|---|---|---|---|
| 1 | Sección «Made for you» con «Only yours» en Home | M:159-160 · D:136-137 · C:features/home/home_screen.dart:159-160 · C:features/home/desktop_home_screen.dart:145-146 | clear (visual); datos: #9 |
| 2 | Tarjeta de mix: insignia, título, subtítulo | M:164-169 · D:141-146 · C:ui/mix_card.dart:14 · `description` en C:domain/mix.dart:13 | clear (visual); contenido en P7 |
| 3 | Número de tarjetas: 2 en móvil, 4 en escritorio, frente a 6 estrategias | M:1392-1395 · D:1158-1163 · A14:§5 · orden en C:features/home/desktop_home_screen.dart:99-105 | ambiguous (P4) |
| 4 | Estrategias `daily`, `discovery`, `deep_cuts`, `artist`, `genre`, `radio` | D-13 · A14:283-290 · C:domain/mix.dart:5 | clear (estructura); alcance en P3 |
| 5 | «Just Landed — Downloaded this week» | D:1162 · D-47 (OQ:480) · **no está** en A14:§5 ni en C:ui/strings/app_strings.dart:335-343 | ambiguous — **bloqueante** (P2) |
| 6 | «Quick picks» y su relación con las recomendaciones | M:174-179, M:1396 · D:1164 · C:features/home/home_screen.dart:161-162 · C:state/lastfm_controller.dart:545-562 | ambiguous — **bloqueante** (P1) |
| 7 | «Because you played AC/DC» con insignia New (3 álbumes, sólo móvil) | M:181-201, M:1398 · 0 resultados en D: · cadena sin pintar C:ui/strings/app_strings.dart:323 · aro C:ui/album_card.dart:48 | ambiguous — **bloqueante** (P1) |
| 8 | Página de mix | **No existe en HTML**: las tarjetas van a `playlist` (M:1393-1394, D:1159-1162) · propia: C:features/detail/playlist_screen.dart:438-482, rutas C:app/routing/mobile_router.dart:61, C:app/routing/desktop_router.dart:150 | clear (D-13: anatomía de playlist, sólo lectura) |
| 9 | Lista y detalle de mixes por API | 0 resultados de `mix`/`recommend` como dominio en S: (sólo texto de matching, importación y `BulkSourceKind`) · `mix`/`mix_item` en A14:101 | missing backend contract |
| 10 | Generación: perfil, candidatos, ranking, diversidad, publicación atómica, tandas | A14:§2-§8 · 0 resultados de `readiness`/`personalization` en S: | missing backend contract (diseño en A14) |
| 11 | Lecturas `user.*`/`artist.*`/`tag.*`/`track.getSimilar` de Last.fm | A14:74-81 · S22:47 · `S:providers/lastfm_client.py` no leído en este encargo: **[?]** a confirmar por el arquitecto | missing backend contract; protocolo sin re-verificar |
| 12 | Presupuesto: clases P3-P5, 20/80, AIMD, equidad | D-67 · D-295.1 · S22:47 · A14:126-136 | missing backend contract |
| 13 | Tope de resoluciones de fondo contra YouTube Music | D-84 · A14:149-171 · grep `ytm_background_resolutions` en `src`: 0 (`m22-scrobbling-inventory.md:50`, sin re-medir) | missing backend contract |
| 14 | Readiness `insufficient`/`warming`/`ready` hasta el cliente | D-49, D-74 · A14:259-265 · **fijo a `insufficient`** en C:data/api/lastfm_status_response.dart:24-25 | missing backend contract |
| 15 | Eventos `personalization.status_changed` e `.invalidated` | A14:186, A14:379-383 · 0 resultados de `personalization` en el manejo de eventos del cliente; sí `account.link_changed` C:data/api/realtime_events.dart:238 | missing backend contract |
| 16 | Tarjeta «Personalise your Home» sin Last.fm | D-14 · C:features/home/home_screen.dart:150-156 · **no está en HTML** (desviación aceptada por D-14) | clear |
| 17 | Tarjeta «Personalization warming up» | D-49 · C:features/home/home_screen.dart:140-149 · hoy sale **siempre** con Last.fm vinculado (#14) | clear al llegar #14; copy `insufficient` frente a `warming` en P9 |
| 18 | Sólo lectura + «Guardar como playlist» | D-13 · A14:436-444 · oculto C:features/detail/playlist_screen.dart:478-479 · cadena C:ui/strings/app_strings.dart:503 · **sin control en HTML** | clear (regla); ambiguous (sitio, P5) + missing backend contract |
| 19 | Pista fuera de la pool: no disponible con Download; generar nunca descarga | D-13, D-81, D-83 · A14:210-211 | clear |
| 20 | «Download all» de un mix | `BulkSourceKind.MIX` S:acquisition/models.py:247 · S:migrations/versions/0032_bulk_download.py:53 · motor único OQ:808 | clear; falta productor |
| 21 | Portada | Degradado en M:1393, D:1159; **mosaico** por defecto en D-41 (OQ:429); pendiente de M23 en D-277.6 · C:features/home/home_screen.dart:473 | ambiguous de bajo riesgo (P6) |
| 22 | Atribución de Last.fm en mixes | D-50, D-65 · A14:417 · hueco `attribution` C:ui/mix_card.dart:106; el parser no le da valor (C:data/api/lastfm_status_response.dart:14-32) | missing backend contract en lo funcional; texto oficial pendiente (A14:417) |
| 23 | Ventaja «Recommendations on Home» encendida | M:1498 · C:features/lastfm/lastfm_screen.dart:579 · C:ui/strings/app_strings.dart:1283 · D-288.2 | clear (se enciende con M23) |
| 24 | Refresco al vincular y desvincular sin reiniciar; purga | D-15, D-66 · A14:401-408 · C:state/lastfm_controller.dart:509-512 · C:state/session_controller.dart:1037-1038 | clear; falta productor (#15) |
| 25 | `auth_error`: mixes obsoletos con aviso y purga a los 7 días | A14:408 · **sin UI en HTML** | clear (regla); copy ambiguous |
| 26 | «Recomendaciones actualizándose» y `last_generated_at` | A14:206, A14:393 · **sin UI en HTML** | ambiguous no bloqueante (P9) |
| 27 | Interruptor «Use my history for recommendations» | M:945, M:1252 · C:features/settings/settings_screen.dart:549 · C:state/preferences_controller.dart:20 · sin resultados en S: · ausente de A14:§2 | ambiguous — **bloqueante** (P11) |
| 28 | Sesión privada fuera de las recomendaciones | D-170, D-173 · OQ:3554 | clear (no llega al servidor) |
| 29 | Señal de loved de Last.fm sin M22b | A14:77, A14:194 · fuera de M22 en S22:46 | ambiguous — **bloqueante** (P3) |
| 30 | Notificación «New release from artists you follow» | M:944 · D-194 (OQ:3715, «llegan con M23») · **sin detección de lanzamientos** en A14 | ambiguous de alcance (P3); recomendado `future` |
| 31 | Refresco manual de un mix | A14:502 · no está en HTML ni en D-13 | ambiguous (P8) |
| 32 | Suelo de pistas reproducibles en un mix | A14:504 | ambiguous — **bloqueante** (P10) |
| 33 | Radio desde una pista o artista («Go to radio») y autoplay al acabar | No hay control en HTML · UI-Q11 (OQ:1049, no bloqueante) · A14:290 sólo la define como mix periódico | future / unsupported; sin decisión |
| 34 | Tile «Your mix» de Browse | M:1450 · D:1136 · retirado por D-151 (OQ:3325) | clear (fuera) |
| 35 | Mixes en Biblioteca o una página «Made For You» | Sin evidencia en HTML | unsupported/unknown; subordinado a P4 |

**Falso positivo descartado:** «Discover music» (M:444, M:929, M:994) es un botón que lleva a Home (`goHome`), no una función de descubrimiento.

---

## 2. Qué piden los prototipos

**Móvil [O].**
- «Made for you» + «Only yours», carrusel de tarjetas 212×238 (M:157-172). Dos mixes: `Daily mix 1 · Riff Engine · AC/DC, Metallica, Zeppelin — built from your week` y `Melora radio · Slow Burn · Quieter picks for the evening` (M:1393-1394).
- «Quick picks», 4 filas, **sin condición** (M:174-179, M:1396).
- «Because you played AC/DC» + «New», 3 tarjetas de álbum (M:181-201, M:1398). `recoUnlocked` se enciende al reproducir (M:1116), en M:1102 **[I: tras una descarga, sin haber leído el contexto]** y al pulsar el interruptor de Last.fm, **incluso al desconectar** (M:1505). D-14 y D-66 se imponen a esto.
- Last.fm: «Scrobble what you play and get sharper recommendations» y «Recommendations on Home» (M:1495, M:1498).
- Privacy: «Use my history for recommendations» (M:945, M:1252).

**Escritorio [O].**
- «Made for you», rejilla `minmax(230px,1fr)`, tarjetas de 216 de alto (D:136-149). Cuatro mixes: los dos anteriores, `Rediscover · Deep Cuts · From the back of your server` y `Fresh · Just Landed · Downloaded this week` (D:1159-1162).
- 5 Quick picks (D:1164). **Sin** «Because you played».

**Ausente en ambos [O].** Página propia de mix (van a `playlist`), «Save as playlist», estados sin vincular y calentando, marca de actualizándose o de última generación, atribución en las tarjetas.

---

## 3. Qué hace hoy el cliente

**Maqueta, no real [O].**
- `personalizedMixesProvider` devuelve `mock_mixes.systemMixes` si está vinculado y `ready`; si no, vacío (C:state/lastfm_controller.dart:534-543). `recommendationsProvider` reutiliza la lista del mix `discovery`, marcado «hueco de dominio» en el comentario (:545-562).
- `MixScreen` busca en `mock_mixes.systemMixes` sin pedir nada al servidor; si no lo encuentra, «This mix could not be found» (C:features/detail/playlist_screen.dart:445-454).
- El parser fija `readiness: insufficient` (C:data/api/lastfm_status_response.dart:24-25).
- **[I]** Con un servidor real nunca se ven mixes. Sólo llegaría a `ready` por `setReadiness` (C:state/lastfm_controller.dart:498) o por `forcedReadiness` (C:state/ui_flags_controller.dart:30); **[?]** quién los llama no se ha terminado de comprobar (búsqueda recortada).

**Lo que se ve hoy sin datos [I, por lectura; no ejecutado].**
| Estado | Home |
|---|---|
| Sin vincular / sin configurar / pendiente / `auth_error` | «Personalise your Home» con «Connect Last.fm» (home_screen.dart:150-156) |
| Vinculado | «Personalization warming up», **indefinidamente**, aunque no exista motor (:140-149) |
| `unknown` | Nada (:139) |
| En todos | Sin «Made for you» ni Quick picks. **«Because you played» no existe** como sección en la lista de `sections` (:135-170) |

**Otros detalles [O].**
- Insignias: `Daily mix`, `Discovery`, `Deep cuts`, `Artist mix`, `Genre mix`, `Melora radio` (app_strings.dart:335-343), frente a `Rediscover` y `Daily mix 1` del prototipo.
- La portada usa un degradado del módulo `mock_catalog`, aunque el mix fuera real (home_screen.dart:473, playlist_screen.dart:477).
- `mixMadeFor` en la cabecera del detalle (playlist_screen.dart:474).
- Modelo `Mix` sin `artwork` ni estado de obsolescencia (C:domain/mix.dart:9-26). Sí tiene `generatedAt` y `description`.
- **Según D-100, M23 retira `C:mock/mock_mixes.dart`.**

**Servidor [O].** No hay tablas, rutas ni eventos de mix o personalización. Lo único preparado es `BulkSourceKind.MIX`.

---

## 4. Decisiones ya tomadas (no se repreguntan)

| D-NN | Contenido |
|---|---|
| D-12, D-194 | Seguir artista es señal de recomendación; las novedades de seguidos «llegan con M23» |
| D-13 | Playlists autogeneradas, privadas, solo lectura, regeneradas, «Guardar como playlist»; seis estrategias; sin descargas automáticas; nombres y algoritmos, abiertos |
| D-14 | Sin Last.fm no hay mixes ni fallback local |
| D-15, D-66 | Refresco reactivo; al desvincular se invalidan mixes |
| D-24 | Borrar un usuario borra sus mixes (OQ:282) |
| D-41 | Mosaico de 4 carátulas por defecto en mixes (OQ:429) |
| D-44 | Loved bidireccional; D-13 lo usa como señal |
| D-47 | «Just Landed», *si se mantiene*, es personal; nunca descargas globales |
| D-49 | Warming up; prohibido el relleno; contenido no presentado como personalizado; sin número rígido |
| D-50, D-65 | Atribución obligatoria; crédito textual y enlaces provisionales, sin logo inventado |
| D-64 | 50 MB de caché de Last.fm por instancia |
| D-67, D-295.1 | 20/80; aplazado a M23 |
| D-74 | Sin mixes en `insufficient`; cobertura compuesta |
| D-81, ADR-0014 | Motor, señales, ranking, regeneración; generar no es descargar |
| D-83, D-84 | Estado de descarga enmascarado por usuario; tope de instancia para resoluciones de fondo |
| «TrackList» (OQ:804-808) | Filas en estados mezclados, cabecera agregada, un solo motor de descarga |
| D-100 | Los mocks se retiran pantalla a pantalla; Inicio, en M23 |
| D-151 | Géneros de Browse vienen de YouTube Music, independientes; «Your mix» fuera |
| D-167 | Criterio de escucha, válido para recomendaciones |
| D-170, D-171, D-173 | Sesión privada fuera; «Clear my history» y «Keep listening history» retirados |
| D-189 | Sin catálogo navegable hasta el Home real (riesgo anotado) |
| D-190 | Accesos de escritorio reales; el Home móvil no ganó secciones en M10 |
| D-277.6 | Mosaicos de mixes, fuera de M28; llegan con M23 |
| M20 (OQ:4458) | Importar un mix personalizado de Spotify avisa de que llega la versión genérica (no afecta a este motor) |
| D-288.2, D-288.8 | Ventaja de recomendaciones atenuada hasta M23; «Powered by Last.fm» hasta que M22/M23 enseñen datos |
| D-293.10 | `chosenByUser` se revisa en M23 |

**Abierto en A14:498-508.** Del owner: 2 (nombres), 3 (refresco manual), 4 (desglose), 5 (suelo), 7 (Home). Del arquitecto: 1 (géneros, ya acotado por D-151), 6 (calibración), 8 (`autocorrect`), 9 (`merge` de `Track`). Notas de A14:514-519: la frase «ruta sólo local» de `lastfm.md` pierde frente a D-14.

---

## 5. Lo que el inventario añade a A14

1. **El coste choca con un catálogo pequeño [I].** A14 fija `mix_new_resolutions_per_run` = 10 **por tanda** y `mix_min_items` = 12, y un mix bajo el mínimo no se publica (A14:143, A14:371). En una instancia con poco catálogo, el primer mix necesita **al menos dos tandas**, y `daily` caduca a 24 h. **[?]** Si una tanda con demanda inicial se repite antes de ese plazo: A14:202 dice que vuelve a tener turno al recargarse la ventana, sin fijar plazo. Afecta directamente a la prueba del owner: su servidor tenía muy pocas pistas reales según la memoria del orquestador (13 el 2026-10-17; sin re-medir).
2. **Un mix mayormente no disponible [I].** `discovery` excluye lo que el usuario ya tiene y `availability_bonus` no filtra (A14:353, A14:369). En esa misma instancia, la experiencia es una lista casi entera con Download. Spotify no tiene este caso. P10 decide esto.
3. **Ruta a `ready` [O, A14:221-250].** Los scrobbles solos suman 55 como máximo, pero con el grafo y los tags se puede pasar de 65. Por tanto, M23 **no exige** M22b para llegar a `ready`. Sin loved ni likes, la dimensión `explicit_preference` queda a cero, sin impedirlo.
4. **Slow Burn [I].** «Quieter picks for the evening» insinúa ánimo u hora, y A14:290 no contempla ninguna de las dos señales.
5. **M23 no cabe en una pieza.** Motor, presupuesto, cliente, tiempo real y guardado son encargos distintos (`agent-boundaries.md`). Propuesta de corte en P3.

---

## 6. Preguntas para el owner

Spotify se cita **sin verificar**; hay que investigarlo antes de presentar estas preguntas como cerradas.

### Bloqueantes

**P1. ¿De dónde salen «Quick picks» y «Because you played»?** El prototipo las tiene como secciones distintas; el cliente hace pasar Quick picks por el mix `discovery` y no pinta la otra. A14 no define ninguna de las dos.
- **Recomendado: A.** Quick picks = pistas sueltas, de un servicio de recomendación aparte, con el mismo requisito de Last.fm (D-14). «Because you played X» en ambas shells, sólo cuando haya una semilla real que nombrar.
- B. Las dos salen de los mixes ya publicados, sin servicio aparte (más barato, repite contenido).
- C. Sólo Made for you en M23; las otras dos, después.

**P2. ¿Qué pasa con «Just Landed»?** No es ninguna de las seis estrategias.
- **Recomendado: A.** Se retira; lo nuevo del usuario ya vive en «Recently added» (D-191).
- B. Séptima estrategia personal: recomendaciones nuevas (D-47). Hay que corregir el subtítulo «Downloaded this week», que insinúa actividad del servidor.
- C. Se aplaza a una mejora.

**P3. ¿Qué entra en M23?**
- **Recomendado: A.** Tres entregas: **M23a** señales, readiness, presupuesto 20/80 y lectura de loved **sólo como señal** (sin M22b); **M23b** generación con Daily, Discovery y Deep Cuts, Home y página de mix reales; **M23c** Guardar como playlist, y Artist, Genre y Radio. Las notificaciones de lanzamientos pasan a `future` (corrige la expectativa de D-194, que hay que anotar).
- B. Las seis estrategias de una vez.
- C. Hacer M22b antes, para tener loved completos.

**P10. ¿Exigimos un mínimo de pistas reproducibles en un mix?**
- **Recomendado: A.** Mínimo configurable y bajo (p. ej. 30 %, valor propio), por debajo se sigue en `warming`. Primera impresión mejor; retrasa mixes en servidores pequeños. No hay referente en Spotify.
- B. Sin suelo, como A14 hoy, con la lista llena de Download.
- C. Sólo pistas con audio (descartado por D-13 y A14:353; se cita por completitud).

**P11. «Use my history for recommendations».** Hoy es local y nadie lo lee en el servidor.
- **Recomendado: A.** Pasa al servidor; apagado, el motor ignora el historial de Melora **pero sigue con Last.fm** (D-14). Debe explicar que no afecta a scrobbles.
- B. Se retira, como D-171 hizo con los otros dos interruptores; la sesión privada ya cubre el caso.
- C. Apagado equivale a no generar mixes.

### No bloqueantes

**P4. ¿Cuántas tarjetas?**
- **Recomendado: A.** Todas las publicadas, carrusel en móvil y rejilla en escritorio, con el orden de `_mixOrder`; sólo en Home, sin página «Made For You» ni Biblioteca. Spotify sí tiene un *hub* propio.
- B. Tope por shell: 2 móvil, 4 escritorio, como el prototipo.

**P5. ¿Dónde va «Save as playlist»?**
- **Recomendado: A.** En la fila de acciones de la cabecera del mix (sin referente en HTML), con confirmación del cambio en el sitio según `ui-feedback.md`.
- B. Sólo en el menú ⋯.

**P6. Portada.**
- **Recomendado: A.** Mosaico de D-41/D-277 en tarjeta y detalle, con el título encima (OQ:4426-4427) y el degradado como reserva.
- B. Degradados del prototipo, que exigiría cambiar D-41.

**P7. Nombres visibles** (A14:501, D-13).
- **Recomendado: A.** Insignia = tipo, título fijo por estrategia («Daily Mix», «Discovery Mix», «Deep Cuts», «<Artista> Mix», «<Género> Mix», «Melora Radio»), subtítulo con 3 artistas reales. Un solo Daily, sin numerar, en M23. Se quita «Riff Engine», «Slow Burn» y su promesa de ánimo.
- B. Varios Daily numerados por afinidad, que es lo que **[sin verificar]** hace Spotify. Requiere agrupar el perfil, no contemplado en A14.
- C. Títulos creativos como el prototipo: exigen generador o lista.

**P8. Refresco manual.**
- **Recomendado: A.** No. Sólo regeneración periódica (A14:502).
- B. Sí, con límite por usuario y consumo de su cuota.

**P9. ¿Cómo se explica la espera?**
- **Recomendado: A.** Sólo el estado, sin desglose ni porcentaje, un mismo texto para `insufficient` y `warming`, y «Updated <fecha>» discreto en un mix con el aviso cuando esté obsoleto.
- B. Mostrar qué falta («te faltan artistas variados»): más claro, pero empuja a escuchar para desbloquear (A14:503).

### Para el arquitecto, no para el owner
Forma del contrato (`status` ampliado o endpoint propio), ADR-0009 §8 en cliente, lista de métodos de Last.fm y su re-verificación, y si `autocorrect` se usa en lecturas (A14:87) aunque M22 no lo envía en escritura (S22:49).
