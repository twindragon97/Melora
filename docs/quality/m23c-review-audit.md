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
