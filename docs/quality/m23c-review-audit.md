# M23c · Revisión y auditoría

## Cliente C1-C7 (`377267f1..90f7b29c`), 2026-11-05

Comprobado por el orquestador: `flutter analyze` limpio y `flutter test` completo con **3770 pruebas, 0 fallos**. Cada pieza vio
su prueba en rojo con una mutación, y todas las mutaciones quedaron revertidas.

### Revisión: FAIL (R-c1 bloquea)

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| R-c1 | media | El Retry del guardado reutiliza la clave pero vuelve a leer `widget.generation`. Con la generación cambiada, el servidor responde 409 `idempotency_key_reused` y el cliente entra en un bucle de Retry. `idempotency_key_reused` y `notFound` no se distinguen | **Arreglar**: la clave y la generación viajan juntas; código propio sin Retry; sin Retry en `notFound`; prueba nueva |
| R-c2 | media | Con Artist o Genre mixes pero sin Daily, Discovery ni Deep Cuts, no aparece la atribución de Last.fm en Home. Las filas nuevas no se anuncian (`liveRegion`) | **Arreglar** |
| R-c3 | media | «Go to radio» sale como botón visible en la cabecera de artista y de álbum, no en un menú | **Owner, D-324**: menú «…» en la cabecera, como Spotify |
| R-c4 | baja | El Retry del aviso no comprueba si hay una petición en vuelo, así que pueden salir dos copias | **Arreglar** junto a R-c1 |
| R-c5 | baja | «Go to radio» no tiene guarda en vuelo: un doble toque apila dos pantallas, y el botón no muestra que está ocupado | **Arreglar** |
| R-c6 | baja | El aviso que sale cuando la pantalla ya no está montada dice «Starting radio…» con «Open» | **Arreglar** (texto de radio lista) |
| R-c7 | baja | El aviso «Building…» fija el shell móvil también en escritorio | **Arreglar** |
| R-c8 | baja | Home no filtra `origin == on_demand` | **Arreglar** (una línea) |
| R-c9 | baja | La lógica de familias está copiada en las dos Home, y `MixScreen` no usa `mixDisplayTitle` | **Arreglar** |
| R-c10 | info | La clave del guardado sale de `listenIdGeneratorProvider` | Renombrar a un generador genérico si se toca |
| — | info | `dart format` reformateó unas 60 líneas ajenas en `playlists_controller_test.dart` | Aceptado, anotado en el commit `3a86297f` |
| — | info | El refresco de la radio depende de que el worker emita `personalization.invalidated` con `scope: mixes` y el id de la radio | **Requisito de S11**, con prueba |

### Auditoría: PASS

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| A-c1 | baja | `Routes.mix` y `Routes.playlist` meten el id del servidor sin codificar | **Arreglar** (`Uri.encodeComponent`) |
| A-c2 | baja (hipótesis) | Un aviso con «Open» o «Retry» puede sobrevivir a un cambio de sesión | **Verificar y arreglar** si el controlador de avisos no se limpia |
| A-c3 | info | `entry_id` sin validar en el cliente | Lo valida el servidor (S10) |
| — | servidor | La clave de idempotencia ligada al usuario, `saved_from_mix_title` propia y `POST /me/radios` con propiedad | Para la auditoría de S8-S10 |

### Correcciones del cliente (`0c731693..f9e990b2`), 2026-11-05

| Hallazgo | Commit | Notas |
|---|---|---|
| R-c1, R-c4 | `12bca7db` | La clave y la generación viajan juntas; `idempotencyKeyReused` propio sin Retry; sin Retry en `notFound`; el Retry no sale si hay otra petición en vuelo |
| R-c2 | `cabcef37` | Atribución una sola vez, en la primera fila pintada; todas las filas dentro de `MadeForYouRegion` |
| D-324, R-c5, R-c6 | `8ee171d8` | Menú «…» (`HeroMoreButton`) en artista y álbum; álbum `ytm:` sin «…»; guarda en vuelo por `tipo:id`; «Your radio is ready» |
| R-c8, R-c9 | `62f08cb1` | `mix_families.dart` único; Home sólo con `origin == system`; `MixScreen` usa `mixDisplayTitle` |
| A-c2 | `a235e1e0` | **Ya estaba cubierto**: `SessionController` llama a `dismiss()` al cerrar sesión. Mi búsqueda fue incompleta. Se añade una prueba de regresión |
| A-c1, R-c7 | `f9e990b2` | `Uri.encodeComponent` en `Routes.playlist` y `Routes.mix` (go_router decodifica, `match.dart:207`); el aviso Building usa `meloraShellProvider`. R-c7 sin prueba |

`flutter test` completo: **3801 pruebas, 0 fallos**; `analyze` limpio. Lo que sigue sin codificar en otras rutas y el shell
fijo a móvil en otros sitios son anteriores a M23c: van a `improvements.md` §47.

### Re-revisión y re-auditoría de las correcciones (`0c731693..847d5068`): PASS, 2026-11-05

- **Primera ronda (`..f9e990b2`):**
  - **Re-revisión: PASS.** Hallazgos nuevos: R-c11 (baja; Home vacía con sólo radios `on_demand`), arreglado en `847d5068`; y R-c12 (baja; aviso de una sesión que llega a la siguiente).
  - **Re-auditoría: PASS.** Hallazgos: A-c4 (info), a mejoras §47.7; y A-c5, igual que R-c12.
  - R-c12 y A-c5 se arreglaron juntos en `c0cd0852`. La auditoría acertó: el guardado tampoco estaba protegido.
- **Segunda ronda (`31ddeddb..847d5068`):**
  - **Re-revisión: PASS.** R-c13 (comentario duplicado) arreglado; R-c14 (info) a §47.5.
  - **Re-auditoría: PASS.** Verificó que la generación sube en cada cierre de sesión y que no hay cambio de usuario sin pasar por no autenticado. A-c6 (info, no alcanzable) a §47.6; A-c7 sin superficie.
- `flutter test` completo: **3811 pruebas, 0 fallos**.
- **El cliente de M23c queda cerrado**, a falta de la integración real contra S9-S11.

## Servidor

### Baterías de integración

| Árbol | Resultado | Notas |
|---|---|---|
| S1 `8a177a11` | 2371 ok, **20 fallos** | Todos son `InvalidColumnReferenceError`: el `ON CONFLICT` del publicador no casaba con el único parcial de 0051. Arreglado en S1-fix `bebce970` (los 5 ficheros afectados dan 42/0) |
| S1+S1-fix+S2+I-S2 `0ae50fda` | **2401 ok, 0 fallos** (1 h 18 min) | El código de S3 y siguientes se escribió con la batería en marcha. Hace falta otra batería sobre el árbol final (incluye la migración 0052) |
| Árbol final `b9a5d911` (+ docs `72f62c05`) | 2472 ok, **2 fallos**, 1 skip (1 h 32 min) | Los dos son guardas de permisos de `test_catalog_schema.py` que no se pusieron al día con concesiones hechas a propósito: la API lee `demand` (0052) y el worker lee las posiciones de `album_track` (0053). Corregidas en `3b92d017`; ese fichero y `test_migration_0053.py` dan 58/0. La 0054 de R-sR1 obliga a otra batería completa |
| Con 0054 y R-sR5 `0b6b7d35` | 2475 ok, **1 fallo**, 1 skip (1 h 31 min) | `test_scrobble_purge::test_batches_of_500…` borró 700 filas en un lote de 500. Pasa solo (6/0). Es el defecto de M22 ya anotado en `m22b-review-audit.md` (el `LIMIT` de la subconsulta con `SKIP LOCKED` no está garantizado) y no lo toca ningún commit de M23c. Se saca a una tarea aparte |

### Revisión del servidor, lado API (`377267f1..994f5d9e`): PASS, 2026-11-05

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| R-sA1 | media | `POST /me/radios` decide «vieja» por `generated_at` (24 h), pero el worker sólo regenera con `next_due_at <= now` (24 h + jitter de hasta un 10 %). Responde 202 sin regenerar y despierta un turno inútil. Además, en una radio vieja no se marca `is_filling` | **Arreglar**: una sola fuente de verdad (`next_due_at <= now` en la API) y una prueba de regresión |
| R-sA2 | media | Reintentar un guardado cuyo mix ya no existe (radio desalojada o purgada) da 404 aunque la copia exista: `_GET_MIX` va antes que `_replay` | **Arreglar**: `_replay` justo después del lock |
| R-sA3 | baja | Dos «Go to radio» simultáneos con semillas distintas pueden dejar 11 radios | **Arreglar**: serializar por usuario antes de contar |
| R-sA4 | baja | Una radio vieja pedida con la demanda en `initial` sólo se rellena y no se regenera | Decidir con R-sA1 |
| R-sA5 | baja | Una radio cerrada sin material queda bloqueada 24 h (responde 200 FRESH) | **Arreglar**: `item_count = 0 AND NOT is_filling` cuenta como vieja |
| R-sA6 | baja | Constante muerta `_GENERATIONS_KEPT` en `mix_save.py:43` | **Arreglar** (borrar) |
| R-sA7 | info | El docstring de 0052 no coincide con el código; el texto «El mix no existe.» en una copia borrada; cerrar el «[A VERIFICAR en S9]» del evento (M9 no emite ninguno) | Documentar |

Revisión del lado de generación y auditoría de seguridad del servidor: en curso al pausar.

### Auditoría de seguridad del servidor (`377267f1..994f5d9e`): PASS, 2026-11-05

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| A-s1 | baja (hipótesis) | Un usuario que pide radios frías sin parar (10/min, rotando por el desalojo) se pone el primero en `claim_next` y puede llevarse casi todo el cubo común de la clase MIX de YouTube Music. Sólo afecta a la disponibilidad | **Decidir mañana**: tope diario de radios nuevas por usuario, o limitar la prioridad |
| A-s2 | baja (hipótesis) | Carrera entre pedir una radio y desvincular Last.fm: `_IS_LINKED` no bloquea, y puede quedar una `on_demand` huérfana que la purga no ve | **Arreglar**: `FOR SHARE` en `_IS_LINKED`, tras verificar los cerrojos de la desvinculación |
| A-s3 | info | `generation` sin tope superior: un valor mayor que int4 da 503 en vez de 409 | **Arreglar**: `le=2**31-1` |
| A-s4 | info | `POST /me/radios` sólo exige sesión, coherente con el resto de rutas personales | Aceptado |
| A-s5 | info | `saved_from_mix_title` no se puede editar; habría que revisarlo si las playlists llegan a ser compartibles | A mejoras |

**Nota para mañana:** R-sA2 propone hacer `_replay` antes de `_GET_MIX`. La auditoría valoró como bueno el orden actual, que comprueba el mix antes que la clave, porque así la clave no sirve para sondear. Las dos valoraciones son compatibles: `_FIND_BY_KEY` filtra por `user_id`, así que adelantar el replay no deja sondear a otros usuarios. Hay que confirmarlo con la re-auditoría del arreglo.

Revisión del lado de generación: en curso al pausar.

### Revisión del servidor, lado de generación (`377267f1..994f5d9e`): **FAIL**, 2026-11-05

No se revisaron por dentro los selectores puros (`artist_mix`, `genre_mix`, `genre_vocabulary`, `radio_mix`, `assembly`). Tienen
pruebas unitarias con mutación, pero conviene una revisión aparte.

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| R-sG1 | **alta** | Una radio `on_demand` que termina con 5-49 pistas y todo decidido nunca pasa a `is_filling = false`. `_PARTIAL_RADIO_SQL` la reclama cada 5 min durante 30 días; además el ciclo se reinicia y los mixes periódicos sin llenar pierden el tope `REGEN_FILL_MAX_TURNS` | **Arreglar primero**: cerrar las radios hechas con pistas al acabar el turno con `none` (hermana de `close_unbuilt_radio`), con prueba de regresión |
| R-sG2 | media-alta | El abandono «sin grafo» cuenta los turnos del ciclo de **todo el usuario**: si se resuelven pistas de un mix periódico, una radio fría se cierra con «Not enough music» antes de que Last.fm lea su semilla | **Arreglar**: no abandonar mientras la radio esté en `unread_graph_refs`, o un contador propio de la radio |
| R-sG3 | baja | El borrado de semillas salidas depende de lo planificado en este turno y de que haya Daily: (a) un Genre que pierde el solape ese turno se borra en vez de regenerarse; (b) un usuario sin Daily nunca limpia | (a) consultar al owner si es la rotación que pide §4.1; (b) arreglar el criterio |
| R-sG4 | baja | El lector de señales carga un snapshot completo en cada turno de cada usuario, aunque no tenga radios | **Arreglar**: un `EXISTS` barato antes de cargar |
| R-sG5 | baja | Igual que R-sA1/R-sA4: una radio vieja con la demanda en `initial`/`filling` no se regenera | Junto con R-sA1 |

Aislamiento multiusuario: **PASS** en las dos revisiones y en la auditoría.

## Estado al pausar (2026-11-05)

- Cliente cerrado: revisión, auditoría y segundas rondas en PASS.
- Servidor: S1-S11 implementados y con integración por pieza. Revisión API PASS (R-sA1..7), revisión de generación **FAIL** (R-sG1..5), auditoría PASS (A-s1..5).
- **Orden de mañana:**
  1. R-sG1 y R-sG2;
  2. R-sA1 + R-sA4 + R-sG5 juntos;
  3. R-sA2;
  4. R-sA3 y A-s2;
  5. R-sA5;
  6. A-s3;
  7. R-sG4;
  8. R-sA6;
  9. decidir con el owner A-s1 y R-sG3(a);
  10. re-revisión y re-auditoría de las correcciones;
  11. revisión de los selectores;
  12. batería completa (la parada al pausar no cuenta);
  13. reconstruir api+worker con 0051-0053 en `melora`, con permiso del owner;
  14. emulador, paquete y APROBADO.

### Re-auditoría de las correcciones del servidor (`ce33e69a..b9a5d911`): PASS, 2026-11-06

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| A-sR1 | baja (hipótesis) | Reintentar en bucle radios cerradas sin material no cuenta para el tope diario: hay turnos del worker sin límite diario, aunque acotados a 10/min | **Aceptado**: es solo disponibilidad, sin subir prioridad, y con el grafo ya leído. Va a mejoras §47 |
| A-sR2 | baja | Si dos usuarios colisionan en el CRC32 del advisory lock 14, uno puede retrasar al otro hasta 5 s | Aceptado, igual que las claves 5 y 11 |
| A-sR3 | info | Las entradas `personalization.radio_on_demand.created` sobreviven a la purga de Last.fm durante 180 días. El Owner ve cuántas radios creó cada usuario y cuándo, pero no la semilla | **Aceptado**, mismo patrón que D-257 |
| A-sR4 | info | El orden de comprobaciones no filtra nada nuevo | — |
| A-sR5 | info | `RuntimeError("no converge")` acabaría en 500; con la clave 14 ya casi no se alcanza | A mejoras §47 |

### Re-revisión de las correcciones del servidor (`ce33e69a..b9a5d911`): PASS, 2026-11-06

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| R-sR1 | media | Falta la segunda mitad de R-sA1. Al volver a pedir una radio cerrada sin material, la API responde 202 pero no marca `is_filling`. Consecuencias: no se pide su grafo, no entra en `_PARTIAL_RADIO_SQL` y el cliente sigue mostrando «Not enough music» | **Arreglar** tras la batería: migración 0054 con `GRANT UPDATE (is_filling) ON mix TO api`, y la API marca `is_filling = true` en esa rama |
| R-sR2 | baja | El worker recalcula la decisión de la API con el estado de ahora. Si la radio se cierra vacía después de un segundo toque, cuenta como pedida y gasta turnos de más (sin bucle) | Mejoras §47 |
| R-sR3 | baja | Una regeneración que publica 5-49 pistas se cierra un turno más tarde | Mejoras §47 |
| R-sR4 | info | `RADIO_ON_DEMAND_FRESH_FOR` está muerto en `radio_on_demand.py` y duplicado en `radio_request.py` | **Arreglar**, junto a R-sR1 |
| R-sR5 | info | `_HAS_FILLING_RADIO` (R-sG4) no tiene prueba de integración | **Arreglar**: prueba con el rol worker |
| R-sR6 | info | Cuarta copia de la derivación CRC32 → int4 | Mejoras §47 |

Cierre: R-sR1 y R-sR4 en `6ed7c805` (migración 0054, unitarias red-first), integración de la reapertura y de la 0054 en `b0682643` (22/0, rojo visto quitando el UPDATE); R-sR5 en `0b6b7d35` (16/0, rojo visto quitando el filtro de `origin`).

### Revisión del arreglo R-sR1 (`3b92d017..6ed7c805`): PASS, 2026-11-06

Ni bucle ni radio colgada: si no ha vencido, se llena por append como una nueva; si ha vencido, se regenera; y en los dos casos se cierra a los 4 turnos si no hay material. Re-pedir sigue sin contar para el tope y sin desalojar, y la respuesta lleva ya `is_filling: true`.

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| R-sF1 | baja | Carrera: el worker cierra con una foto anterior a la reapertura y la radio vuelve a «Not enough music» sin reintento real (el grafo ya era conocido, el resultado sería el mismo) | Mejoras §47 |
| R-sF2 | baja | La reapertura marca `regeneration` aunque se llene por append, y ese turno también regenera los mixes periódicos vencidos (ya pasaba antes) | Mejoras §47 |
| R-sF3 | baja | La reapertura no mueve `next_due_at`: si vence a mitad del llenado, pasa de append a regenerar | Mejoras §47 |
| R-sF4 | info | Comentarios de `radio_request.py:74` y del docstring de `radio_is_stale` («regla única») no cuentan el caso de la reapertura; orden de imports en `tests/unit/test_radio_request.py` | Mejoras §47 |

### Auditoría del arreglo R-sR1 (`3b92d017..6ed7c805`): PASS, 2026-11-06

El permiso es el justo: solo `UPDATE (is_filling)`, con el downgrade simétrico. El aislamiento por usuario está confirmado (`_LOCK_EXISTING` y el UPDATE filtran los dos por `user_id`). Re-pedir sigue sin contar para el tope, y la guarda de `test_catalog_schema.py` no se debilita.

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| A-sF1 | baja | No hay tope de reaperturas. Lo acotan la cadencia del worker, los 4 turnos y el rate limit de 10/min | Mejoras §47 |
| A-sF2 | info | `mix` no tiene RLS: el aislamiento depende del filtro por `user_id` en SQL, como desde antes de 0054 | Anotado |

## Emulador (2026-11-06, `melora` en 0054, api+worker reconstruidos con HEAD `a1cf825c`)

Con permiso del owner: turno forzado para `joel` (demanda `initial`) y «Go to radio» contra su Last.fm real.

| Escenario | Resultado |
|---|---|
| Home: filas Artist mixes y Genre mixes | **OK**. «Powerwolf Mix» y «Power Metal Mix», con mosaico y artistas. Se llenan por turnos (13 → 18 pistas en unos minutos). La radio a demanda no sale en Home, como se diseñó |
| «Go to radio» desde el menú de una pista | **OK**. Abre al momento «Majestica Radio» con «Building your radio…»; el worker la llenó en unos 3 min (21 pistas) y al volver a pedirla abre la misma, con 30 pistas y la pista semilla primero |
| «Save as playlist» | **OK**. «Powerwolf Mix · Nov 6» con 13 pistas, aviso «Saved to Your Library · Open», y en la playlist «Saved from Powerwolf Mix». Dos toques seguidos crean dos copias (D-322.5) |
| Menú «…» de artista y álbum (D-324) | **FALLO (E1/E2)**. No aparece en ningún álbum ni artista reales: el servidor da ref `ytm:` a todo álbum con `browse_id` aunque tenga `album_id`, y el cliente oculta el menú con ref `ytm:`. Los artistas seguidos abren su página viva, que no trae el id de catálogo. Arreglo en curso |
| Tope diario | No se prueba contra Last.fm real: lo cubren las integraciones `test_d3251_*` de `test_radio_request_route.py` |

### Arreglo E1-E3 (`c3c0464c`, `b56e8fed`, `17d90f9d`), 2026-11-06

- E1, cliente: el menú del álbum depende de que tenga `album_id`, sea cual sea la ref.
- E2, servidor: `artist.catalog_artist_id` en la página externa del artista.
- E3, cliente: el menú también en la página viva del artista catalogado.

Pruebas: cliente 3823/0; servidor 6246/0 en unitarias e integración del fichero 17/17. Las tres se vieron en rojo.

**Revisión: PASS. Auditoría: PASS.**

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| B1 | baja | `catalog_artist_id` sale aunque el artista esté oculto por D-150, así que se puede pedir la radio de un artista que creó una búsqueda y aún no tiene audio. Es el mismo criterio que ya siguen la búsqueda y la biblioteca externa | Aceptado igual que en la búsqueda. Filtrar las tres rutas a la vez va a mejoras §47 |
| B2 | baja | El JSON de `go_to_radio_external_artist_test.dart` no incluye `on_your_server` ni `user_state` | Mejoras §47 |
| info | — | En un álbum `ytm:` catalogado, guardar, reproducir y descargar siguen el camino externo y la radio el de catálogo. Es intencionado (M10/D-269) | Anotado |

La auditoría no ve información nueva: el id es global, sin `user_id`, y ya lo exponía la búsqueda. El servidor sigue validando la entidad en `_seed_of`.

**Emulador tras el arreglo** (api y worker reconstruidos con E2, app con E3):

- El «…» aparece en «Power Train», abierto desde Library → Albums. Su radio abre «Majestica Radio», porque la de álbum se siembra por el artista.
- En Gloryhammer, desde Library (página viva), crea «Gloryhammer Radio», que el worker llena en segundos.

**D-324: OK.**

Playlists de prueba: no las borro. La interfaz avisa de que borrar «cannot be undone», y el borrado permanente queda en manos del owner. Son tres: «Powerwolf Mix · Nov 6» y dos «Majestica Radio · Nov 6».

La fila de la radio sugerida en Home **no la vi en pantalla**. La base de datos tiene la radio `system` «Majestica Radio» con 25 pistas, creada a las 14:23, pero todas las capturas de Home son anteriores. Hay además una «Majestica Radio» `on_demand` con el mismo título, como permite el 3/3/1.

Observación para el owner: el ✓ de «Save» se queda puesto aunque el mix siga creciendo; la copia guardada tiene las pistas del momento del toque.

## Hallado después del APROBADO (2026-11-06, en el barrido de M24a-1a)

E2 (`b56e8fed`) añadió `artist.catalog_artist_id` a la página externa del artista, pero sólo se ejecutaron
`test_artist_identity_pages_i2.py` y `test_external_album_route.py`. Se quedó sin ejecutar
`tests/integration/test_external_pages_route.py::test_artista_devuelve_albums_singles_y_related_con_la_forma_del_contrato`,
que compara el dict exacto. Falló en sus dos variantes y lo detectó el lote 2 del barrido. Se arregló en `f5ec8e23`
añadiendo la clave esperada, sin cambiar producción.

**Lección:** una pieza sin migración que cambia la forma de una respuesta tiene que ejecutar todas las pruebas que la
comparan. Para encontrarlas, buscar con grep la ruta o el nombre del campo vecino. No basta con ejecutar sólo las que
tocó el agente.
