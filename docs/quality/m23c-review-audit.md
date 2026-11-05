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
