# M27: tercera re-revisión del cliente (CF6 a CF9 y el deflake)

- **Alcance:** `git diff 6d4b458f..HEAD -- MeloraClient`. Entran f15e53c9 CF6, 15d8da55 CF7, fa741999 CF8, ed51ac48 (deflake, solo pruebas) y d1326c82 CF9 (D-250). Solo se revisa este diff.
- **Revisiones anteriores:** `docs/quality/m27-rereview-client.md` (BLOCK) y `docs/quality/m27-reaudit.md`.
- **Medido por el orquestador, no re-ejecutado:** `flutter test` 2648 en verde, `flutter analyze` limpio y el fichero E2E 5/5.
- **Revisor:** code-reviewer (read-only), 2026-10-26.

## Veredicto: PASS

No hay hallazgos bloqueantes. Los que quedan son de severidad baja y se pueden dejar en improvements o cerrar con un cambio de una línea. El diff toca el cierre de sesión (H-2 y H-3), así que debe pasar también por `security-auditor`.

## Cierre de los hallazgos anteriores

| id | estado | evidencia |
|---|---|---|
| N1 | cerrado | `ui/artwork_provider.dart:351-358`: el `catchError` desaloja `key` de la `imageCache` en un microtask. `loadGeneration` sigue formando parte de `==`/`hashCode`. Hay prueba de volver a montar después de un fallo en `artwork_image_server_test.dart` |
| N2 / RA-1 | refutado, y lo confirmo | `invalidate` conserva la instancia del notifier. Además, en riverpod 3.3.2 `invalidateSelf` (`riverpod-3.3.2/lib/src/core/element.dart:808-821`) llama a `runOnDispose()` de forma síncrona, así que `loader.dispose` y `renewer.dispose` se ejecutan dentro del propio `invalidate`. Hay prueba de regresión de salir, entrar, cargar y fusionar |
| N3 | cerrado según D-250 | Ver «Puntos que pediste comprobar». Ningún camino deja el brillo más allá de 5 s |
| N5 | cerrado | `ui/artwork_image.dart:452`: tras un 401, el respaldo es de 30 s. `_syncEntry` (393-402) cancela `_retryTimer` cuando llega el ticket nuevo y vuelve a cargar con otra generación |
| N6 | cerrado en el código | `_coverEpoch` se incrementa en `_resetRequests` y se captura en el `errorBuilder`. Su prueba no discrimina (ver B-4) |
| H-2 | cerrado para el lote en cola | `artwork_ticket_renewer.dart:98-104` y `session_controller.dart:832`. Lo que ya está en vuelo no queda cubierto (ver B-2) |
| H-3 | cerrado en parte | Un cargador desechado ya no escribe en disco (`artwork_provider.dart:269-271`), pero el orden del cierre deja una ventana abierta (ver B-1) |

## Puntos que pediste comprobar

- **El cargador se invalida con portadas a medio cargar.** Las futuras en vuelo terminan con normalidad. `_serial` libera su hueco en el `finally`, así que ningún `_waiting` se queda colgado. Los bytes se devuelven y pintan, pero no se escriben en disco. Como `ArtworkImageProvider` deja `loader` fuera de la identidad, una portada montada después del relogin con la misma `(id, perfil, gen)` puede engancharse a la entrada pendiente del cargador viejo. El resultado es correcto, solo que no queda en disco y la próxima vez se vuelve a descargar. Coste de rendimiento menor; no es un defecto.
- **CF7 frente a un reintento con éxito.** No hay carrera. Cada reintento incrementa `_loadGeneration` (`_requestIfNeeded:384`), y con ello la clave es distinta. El microtask del desalojo se encola antes de que se propague el error y se ejecuta antes de cualquier `build` o postFrame, así que no puede borrar una entrada nueva con la misma clave. `evict` con `includeLive` solo puede afectar a quien comparte el mismo completer, que también ha fallado.
- **CF8 + CF9 (401).** Un 401 renovable pone `_hasFailed = true` (línea 444), así que el brillo se apaga en el acto. Durante los 30 s de respaldo solo se ve el BlurHash quieto: no parece una espera infinita. El ticket nuevo vuelve a cargar sin volver a encender el brillo, porque `_syncEntry` no reinicia `_hasFailed`. Un segundo 401 es terminal.
- **CF9 y los caminos terminales.** El brillo no puede pasar de 5 s en ningún caso: `_shimmerStopTimer` lo corta siempre y solo `initState`/`didUpdateWidget` lo reinician. Son terminales y lo apagan antes del tope: `ArtworkUnavailable`, el segundo 401, `_tries >= _maxTries` (también una pending con el canal abierto, `_maxTries = 1`) y cualquier error que no sea `ArtworkLoadException` (por ejemplo, fallo de decodificación, cuyo `result` es nulo). Solo `Pending` y `RateLimited` con intentos por delante, más la rama `_loadedEntryKey != _entryKey`, que recarga, dejan seguir la ventana. No falta ningún camino.
- **Movimiento reducido.** `shimmer` es nulo siempre que esté activo `disableAnimations` o `reduceMotion` (líneas 527-535). En ese caso el `errorBuilder` y el `frameBuilder` devuelven `SizedBox.shrink()` y se ve el BlurHash quieto. Correcto.
- **Deflake.** `_expectPainted` (`artwork_end_to_end_test.dart:215-225`) espera tiempo real con `runAsync` y llama a `pump()` sin duración, que no adelanta el reloj falso. Las comprobaciones de tiempo (300 ms, 4,95 s, 5 s, fundido a 100/250 ms) no se debilitan. Si lo que se espera depende de un temporizador del reloj falso, el bucle falla de forma visible tras unos 5 s reales, en lugar de pasar en falso.

## Hallazgos

| sev | archivo:línea | problema | arreglo |
|---|---|---|---|
| Baja (B-1) | `state/session_controller.dart:872-874`, `292-297`, `925-927`, `1054-1056` | En todos los caminos de cierre, `_clearStoredCredentials()` (que vacía la caché de disco y se espera con `await`) va **antes** de `_resetToAuthRequired()`, que es el que invalida el cargador. Si una descarga termina mientras se vacía la caché, `_isDisposed` sigue en falso y recrea un fichero en la caché recién vaciada: justo lo que H-3 quería evitar. La prueba de H-3 libera la respuesta *después* de `onSessionEnded`, así que no cubre esa ventana. D-249 establece que la caché no es secreta, por eso el impacto es bajo | Invalidar `artworkLoaderProvider` (o llamar a `_clearUserScopedState`) antes de vaciar la caché, o vaciarla después del reset. Añadir una prueba que libere la respuesta durante el borrado |
| Baja (B-2) | `state/artwork_ticket_renewer.dart:85-95` y `data/api/artwork_tickets.dart:151` | H-2 cubre el lote en cola, pero no el que ya está en vuelo. Si esa renovación termina con éxito después del cierre, `mergeAll` mete tickets pedidos con la sesión anterior en el almacén ya reiniciado (misma instancia de notifier). Es improbable, porque el logout del servidor suele invalidar antes el bearer, y no es una regresión de este diff. Se deja anotado para `security-auditor` | Que el renovador no fusione si se desechó mientras la petición estaba en vuelo (comprobar `_isDisposed` antes de devolver o pasar la fusión al renovador), o etiquetar la petición con la época de la sesión |
| Baja (B-3) | `ui/artwork_provider.dart:351-358` | El `catchError` que relanza con `throw error` pierde la traza original del fallo de carga o decodificación | Recibir también `StackTrace stack` en el manejador y relanzar con `Error.throwWithStackTrace(error, stack)` |
| Baja (B-4) | prueba «N6: el fallo de la portada anterior...» en `test/integration_widget/artwork_end_to_end_test.dart` | Tal como reconoce el propio commit, la prueba pasa aunque se quite `_coverEpoch`, porque `Image` limpia el error al cambiar de proveedor. La guarda del código está bien, pero no queda protegida contra una regresión | Forzar que el postFrame del fallo viejo llegue después de `_resetRequests` (por ejemplo, un fallo síncrono y el cambio de `artworkId` en el mismo fotograma) y verificar que `_tries` y la petición nueva no se ven afectados. Si no se puede, anotarlo en improvements |
| Nit (B-5) | `ui/artwork_image.dart:302` | El comentario «Tras el primer fallo el brillo no vuelve (§3.6): lo apaga el 404» ya no describe el comportamiento con D-250: un `pending` o un 429 con intentos por delante no lo apaga | Reescribirlo: un resultado terminal, un fallo genérico o un 401 apagan el brillo y no vuelve; `pending`/429 con intentos por delante no (D-250) |

## Siguiente paso

`security-auditor` sobre este mismo diff: cierre de sesión (H-2, H-3, B-1, B-2) y la caché de imágenes en memoria que sobrevive al relogin. Esto último no es nuevo y la carátula es catálogo global, pero conviene que quede anotado.

