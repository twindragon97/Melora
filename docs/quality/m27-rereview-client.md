# M27 — re-revisión del cliente (diff de arreglos CF1-CF5)

- **Alcance:** `git diff a9c737b9..6d4b458f -- MeloraClient` (5fa8910c CF1, 4c42e0b7 CF2, b4971698 CF3, da2b6969 CF4, 6d4b458f CF5). Sólo este diff.
- **Revisión anterior:** `docs/quality/m27-review-client.md` (BLOCK).
- **Medido por el orquestador, no re-ejecutado:** `flutter test` 2640 en verde con salida 0 y `flutter analyze` limpio, ambos sobre 6d4b458f.
- **Revisor:** code-reviewer (read-only), 2026-10-26.

## Veredicto: BLOCK

Hay dos hallazgos altos: N1 y N2. La batería no ve ninguno de los dos. En todos los `setUp` se hace `imageCache.clear()`, y ninguna prueba vuelve a montar una portada después de un fallo ni de un relogin.

## Cierre de los hallazgos anteriores

| id | estado | evidencia |
|---|---|---|
| R-H1 | cerrado en el primer montaje. Al volver a montarla, ver N1 | `ui/artwork_image.dart` `_requestIfNeeded`: si está `pending` sin canal hace hasta 3 intentos; con canal hace una petición a los 5 s; el comentario de `artwork_realtime_sync.dart` está corregido |
| R-H2 | cerrado con el widget montado. Al volver a montarla, ver N1 | `_onLoadFailed` espera el `Retry-After` y luego incrementa la generación; `ValueKey(generation)` |
| R-H3 | cerrado | `_clearStoredCredentials` se usa en `signOut`, en `revokeSession` (la actual), en `revokeAllSessions`, en `onSessionEnded` y en `RefreshSessionEnded`, y las pruebas cubren cada camino |
| R-M1 | cerrado | `isValidArtworkProfileName` está en el parser y en `isValidKey`. Las pruebas cubren `../x`, `a/b` y 33 caracteres; no hay caso con barra invertida, aunque la expresión regular la excluye igual |
| R-M2 | cerrado | `catchError` en la cadena; `delete` tolera `PathNotFoundException`; los ficheros que no se pueden borrar se saltan |
| R-M3 | cerrado (renovación proactiva y reactiva). Ver N4 y N5 | `ArtworkTicketRenewer` |
| R-L1 | parcial | El almacén se reinicia y `_usage.clear()` está bien, pero introduce N2. Falta `imageCache.clear()` al cerrar sesión, y `_blurhashImages` sigue sin tope y sin `dispose` |

## Hallazgos nuevos

| sev | ubicación | problema | arreglo |
|---|---|---|---|
| **Alta** | `ui/artwork_provider.dart` `loadImage`/`_decode` (~:339-360); `ui/artwork_image.dart` `_loadGeneration` | **N1. Los fallos se quedan en `imageCache` para siempre, y al volver a montar la portada se repiten.** `ImageCache.putIfAbsent` registra el oyente sin `onError` (`flutter/lib/src/painting/image_cache.dart:435`), así que un completer con error se queda en `_pendingImages` y se reutiliza (`:330-336`). `ImageStreamCompleter.addListener` repite `_currentError` (`image_stream.dart:548-550`). `NetworkImage` y `ResizeImage` lo compensan con `addEphemeralErrorListener` → `evict` (`image_provider.dart:1425-1440`). `ArtworkImageProvider` se limita a lanzar. Al volver a montar, `_loadGeneration` arranca en 0. Las generaciones 0, 1 y 2 que ya fallaron en el montaje anterior devuelven el error guardado sin tocar ni el cargador ni el disco. Son tres fallos seguidos, y el último es definitivo aunque los bytes ya estén en disco. Caso real: una portada `pending` sin canal agota los 3 intentos, el usuario sale de la pantalla y vuelve cuando la portada ya está lista, y se queda en BlurHash. Con canal, cada vez que se vuelve a montar espera el `Retry-After` de la generación 0. Además los completers con error no se liberan nunca | En `loadImage`, añadir un oyente efímero de error que haga `scheduleMicrotask(() => imageCache.evict(key))`, como hace `NetworkImage`. Con eso basta `ValueKey(generation)` en `Image`, y se puede quitar `loadGeneration` de `==`/`hashCode`, lo que también evita que dos portadas de la misma carátula en generaciones distintas decodifiquen dos veces. Prueba: un fallo, desmontar, montar con bytes disponibles y que pinte sin esperar, **sin** limpiar `imageCache` entre medias |
| **Alta** (probable; confirmar con prueba) | `state/artwork_providers.dart:61`; `state/session_controller.dart:828` | **N2. CF2 invalida `artworkStoreProvider`, pero el cargador conserva el notifier viejo.** `artworkLoaderProvider` captura `ref.read(artworkStoreProvider.notifier)` en una clausura. En riverpod 3.3.2 los Notifier **se recrean** al reconstruirse el proveedor (CHANGELOG de riverpod 3.0, línea 212), y leer `state` desde un Ref desmontado lanza `UnmountedRefException` (`ref.dart:239-241`). El cargador no se reconstruye al cerrar sesión: `_resetToAuthRequired` conserva `server`, y `baseUrl`, los perfiles, la caché y `sessionDioProvider` no cambian. Tras cerrar sesión y volver a entrar sin reiniciar la app, `resolveUrl` → `store.lookup` lanza. Todas las portadas que no estén en disco fallan, y el disco se acaba de vaciar con D-249. Resultado: tres intentos y BlurHash en toda la sesión | Leer el almacén en el momento de usarlo (`ref.read(artworkStoreProvider)[id]` dentro de `resolveUrl`), o hacer que el cargador observe el notifier. Prueba: iniciar sesión, cerrarla, volver a iniciarla y que cargue una portada que no está en disco |
| Media | `ui/artwork_image.dart` `_onLoadFailed` (`_hasFailed = true` con cualquier resultado) | **N3. Un `404 pending` con `Retry-After` se ve como un fallo.** Sin canal, el 404 llega en un RTT y apaga el brillo. La espera queda igual que el BlurHash definitivo de D-246.3. Esto cumple la spec (§3.6: «se apaga ... con el `404` del fetch-through»), pero choca con la guía §3 («una espera nunca se parece a ... un fallo»). Es la pregunta abierta 3a | Es decisión del owner. Mi recomendación: con `ArtworkPending`/`ArtworkRateLimited` y cupo restante, no marcar `_hasFailed` y dejar que la ventana de brillo ya abierta (5 s como mucho) siga corriendo. No es volver a encenderlo, así que es compatible con «sin reencender». Si se acepta, cambiar §3.6 |
| Baja | `state/artwork_ticket_renewer.dart:219-238` | **N4. El renovador no depende de la sesión.** `_lastProactive` no tiene tope y sobrevive al cerrar sesión: el enfriamiento del usuario A se aplica al usuario B. Una renovación de A que todavía está en vuelo fusiona tickets de A en el almacén recién reiniciado de B, que es el problema de R-L1 en una ventana estrecha | Invalidarlo junto a `artworkStoreProvider`, u observar `user.id` en el proveedor |
| Baja | `ui/artwork_image.dart` `_onLoadFailed`, rama `ArtworkUnauthorized` | **N5.** Después de encolar la renovación por un `401`, programa además un reintento a los 5 s con el ticket viejo. Si la renovación tarda más de 5 s, ese reintento gasta el único `401` permitido y la portada queda definitiva | Volver después de encolar la renovación y dejar que el ticket nuevo dispare la recarga; poner un reintento de respaldo sólo si la renovación falla |
| Baja | `ui/artwork_image.dart` `_resetRequests` y `errorBuilder` | **N6.** Al reciclar una fila (cambia `artworkId`), la generación vuelve a 0 y `_failureHandledGeneration` a -1. Un `postFrameCallback` pendiente de la carátula anterior con `generation == 0` pasa el filtro de `_onLoadFailed` y gasta un intento de la nueva. Es una ventana de un fotograma | Comprobar también el `artworkId` (o un token de época) en el callback |
| Info | `_requestIfNeeded` / `_syncEntry` | `_backupTimer` no se cancela cuando una `pending` pasa a `available`. Sólo provoca una reconstrucción de más | Opcional: cancelarlo en `_syncEntry` |
| Info | `_ServerCover`, cupo de intentos | El cupo de 3 es por montaje, no «por carátula y sesión de la app» (§3.6), y al volver a montar se renueva. El hold de `Retry-After` del cargador evita martillear la red | Anotarlo como desviación o llevarlo al cargador |

## Respuestas a las preguntas del encargo

- **Temporizadores:** `dispose` y `_resetRequests` cancelan `_backupTimer` y `_retryTimer`, y todos los callbacks comprueban `mounted`. El renovador cancela su rebote en `onDispose`. No hay fugas. La prueba «al desmontar se cancelan los reintentos» lo cubre.
- **Bucles entre CF1 y CF5:** están acotados. Por la vía proactiva, como mucho una renovación cada 5 min por id. Por la reactiva, un `401` por montaje. `_syncEntry` reinicia el cupo sólo cuando cambia la entrada. No he visto ningún bucle sin tope, aparte de la repetición al volver a montar (N1).
- **`loadGeneration` en la identidad:** no satura la caché, porque sólo crece con fallos. Pero es un parche sobre la falta de `evict`, y al volver a montar es justo lo que hace dañino a N1. Con el `evict` sobra.
- **`invalidate(artworkStoreProvider)` con widgets que lo leen:** los widgets que lo observan reciben `{}` y `_syncEntry(null)` se reinicia bien. El problema está en quien lo capturó con `read` (N2).
- **`_usage.clear()` en `build`:** es correcto. En riverpod 3 el notifier se recrea igualmente, así que no hace daño. El comentario «puede sobrevivir a invalidate» es inexacto para la 3.3.2.
- **Pregunta 3a (sin canal, el brillo casi no se ve):** ver N3. Cumple la spec y choca con la guía; lo decide el owner.
- **Pregunta 3b (petición colgada):** se acepta. `ArtworkBytesClient` usa `sessionDioProvider` → `createMeloraDio`, el `Dio` compartido de la sesión, y los tiempos de espera quedan en manos de ese cliente. Además, `_inFlight` en el cargador haría que un relanzamiento se uniera a la misma petición, así que relanzar no ganaría nada.
- **Guía §3, movimiento reducido:** el brillo y el fundido dependen de `reduceMotion`, y los reintentos no vuelven a encender el brillo. Está bien. Lo de «una espera parece un fallo» está en N3.
- **Pruebas:** tienen sentido para el primer montaje (pending sin canal, respaldo con canal, 429, ticket renovado, desmontar, brillo, lote de renovación, segundo 401, disco). Las de R-H3 recorren los cinco caminos de salida. No ven N1, porque limpian `imageCache` y no vuelven a montar, ni N2, porque no prueban un relogin seguido de una carga.

## Antes del paquete de prueba

Arreglar N1 y N2, cada uno con su prueba de regresión, y decidir N3 con el owner. N4 y N5 caben en el mismo diff. El diff resultante vuelve a revisión. `security-auditor` debe ver N2 y N4 (aislamiento entre usuarios), además de lo que ya tenía pendiente.
