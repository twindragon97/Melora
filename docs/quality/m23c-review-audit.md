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
