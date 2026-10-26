# M27 — cuarta revisión del cliente (CF10, CF11)

Alcance: `git diff d1326c82..HEAD -- MeloraClient` (020f132e CF10, 04a458b5 CF11). Batería y analyze los midió el orquestador sobre 04a458b5 (2653 en verde, analyze limpio); no se han vuelto a ejecutar.

## Veredicto: PASS (con hallazgos bajos)

El cierre de sesión es una superficie sensible, así que esto pasa a `security-auditor` aunque el veredicto sea PASS.

## Cierre de lo anterior

| id | estado | evidencia |
|---|---|---|
| B-1 / RA3-1 | cerrado para la descarga en vuelo; queda un residuo (R4-1) | `_clearStoredCredentials` invalida el cargador y el renovador antes de cualquier espera; la generación de `write` descarta lo que ya había pasado `_isDisposed`. La parte de Windows (borrado frente a un temporal abierto) sigue inferida y sin prueba |
| B-2 / RA3-2 | cerrado | `state` del Notifier llama a `readSelf()` y este a `flush()` (riverpod-3.3.2 `element.dart:504-505`), así que `mergeAllIfEpoch` ve la reconstrucción pendiente. La renovación y la relectura del canal pasan por `renew`. La prueba CF11 discrimina: `mergeAll` también lee `state`, de modo que sin la época la fusión acabaría en el almacén de B |
| B-3 | cerrado | `Error.throwWithStackTrace(error, stack)` |
| B-4 | **abierto y sin anotar** | Ningún commit lo toca y no está en `improvements.md`. Lo tiene que decidir el orquestador o el owner |
| B-5 | cerrado | El comentario de `_hasFailed` ya sigue D-250 |

## Hallazgos nuevos

| sev | ubicación | hallazgo | remedio |
|---|---|---|---|
| Baja (R4-1) | `session_controller.dart` `_clearStoredCredentials` y `artwork_providers.dart:53-74` | Residuo de RA3-1. Tras la primera invalidación, el árbol sigue montado y `authenticated` mientras se esperan `tokenStore.clear()` y el borrado, y el almacén aún tiene las plantillas. Un `ref.read(artworkLoaderProvider)` en esa ventana (scroll, o el reintento de D-250 de una portada en `pending`) **recrea** el cargador. Esa descarga se hace con la generación nueva y, si su `rename` llega después del borrado, el fichero sobrevive. Es estrecho, pero es la misma clase de fuga de nombres que RA3-1 | Invalidar también `artworkStoreProvider` antes de esperar: con el almacén vacío, `resolveUrl` devuelve `null` y no puede salir ninguna descarga. Otra opción es volver a subir la generación (o vaciar) después de `_resetToAuthRequired` |
| Baja (R4-2) | `session_controller.dart` `generationBump` | El futuro de `cache.clear()` se crea antes de `await tokenStore.clear()` y no recibe oyente hasta entrar en el `try`. Si el borrado falla entretanto (justo el caso de Windows de RA3-1), Dart lo notifica como error asíncrono no capturado. Lo mismo ocurre si `tokenStore.clear()` lanza. La salida se completa igual, pero se incumple el «deliberadamente no bloquea» | Separar la subida síncrona de la generación del borrado y esperar el borrado dentro del `try`, o poner el manejador al crear el futuro. De paso desaparece el doble borrado del mismo directorio (`cache.clear()` y luego `artworkCacheClearerProvider`) |
| Baja (R4-3) | `artwork_store.dart` `get epoch` | El getter devuelve `_epoch` sin leer `state`, al contrario que `mergeAllIfEpoch`. Una renovación que empiece con el almacén invalidado pero aún sin reconstruir captura la época vieja y su resultado se descarta. En la práctica solo pasa con lotes que empiezan entre el cierre y la primera lectura, y esos son del usuario anterior (`ref.read(.notifier)` y `pendingIds` ya fuerzan la reconstrucción). `changeServer` descarta, y es correcto. No se ha encontrado ninguna renovación legítima de la misma sesión que se pierda | Que `epoch` lea `state` primero, para que las dos lecturas sean simétricas. Es una línea |
| Baja (R4-4) | `artwork_provider.dart` `_removeEmptyDirectory` | Una escritura obsoleta A puede borrar el directorio entre el `create` y el `writeAsBytes` de una escritura nueva B. Entonces B lanza y la carga falla una vez (se recupera al reintentar). Un directorio vacío no filtra nada (RA3-1 iba de nombres de fichero), así que este `rmdir` añade una carrera sin aportar privacidad | Quitarlo y relajar la primera prueba unitaria de CF10 a «no hay ficheros», o aceptarlo y documentarlo |
| Baja (R4-5) | `artwork_tickets.dart` (import de `../../state/artwork_store.dart`) | Es la primera dependencia de `data/api` hacia `state`: se invierte el sentido de las capas. Antes había un callback | Pasar dos funciones (`int Function()` y `bool Function(int, List<ServerArtwork>)`) o una interfaz pequeña definida en `data` |
| Nit | `session_controller.dart` `_clearUserScopedState` | `PaintingBinding.instance` va directo, sin un seam. Por eso seis ficheros de pruebas de estado necesitan ahora `TestWidgetsFlutterBinding.ensureInitialized()`. No oculta nada relevante: instala `HttpOverrides` simulados, pero estas pruebas usan adaptadores de Dio y cada fichero se aísla | Un proveedor tipo `artworkCacheClearerProvider` |
| Nit | `_clearUserScopedState` | Invalida otra vez el cargador y el renovador, ya invalidados en `_clearStoredCredentials` en todos los caminos de cierre. Es idempotente; los comentarios H-2/H-3 describen ahora una segunda pasada | Ajustar el comentario |

## Preguntas del encargo

- **¿Leer `state` en `mergeAllIfEpoch` tiene efectos?** Solo adelanta una reconstrucción que ya estaba pendiente; sin `invalidate` pendiente no hace nada. Durante la sesión, el almacén solo se invalida en `_clearUserScopedState` (su `build` no observa nada), así que no puede reiniciar el almacén de un usuario activo.
- **¿`imageCache.clear()` sobre todas las imágenes?** Aceptable. Flutter hace lo mismo cuando hay presión de memoria, y el coste es volver a decodificar los recursos de la pantalla de login. `ImageCache` no permite recorrer sus claves, así que no se puede desalojar solo lo de las carátulas sin llevar un registro propio.
- **¿`ensureInitialized` oculta algo?** No (ver la segunda fila Nit).
- **¿Carrera del `rmdir` con una escritura legítima?** Sí, estrecha (R4-4).

## Pruebas

- **CF11 RA3-2 (session_controller_test):** significativa. Discrimina, por lo dicho en la tabla de cierre.
- **D-249 imageCache:** válida, pero solo comprueba `clear()` (pendientes) y no `clearLiveImages()`. Además cambia `maximumSize = 10` de forma global y no lo restaura (nit).
- **CF10 en session_controller_test:** pasa por H-3 y no por la generación. Cuando el sustituto del borrador suelta la descarga, el cargador viejo ya está desechado (`_isDisposed`) y `write` nunca se llama. Sí demuestra el nuevo orden de invalidación, que es lo que importa para B-1, pero su etiqueta promete más.
- **CF10 en artwork_provider_test, «clear() a mitad de write»:** es la única que ejercita la generación, y solo en la primera comprobación (tras `create`). La rama posterior a `writeAsBytes` (`_discard(temp)`) no tiene prueba.
- **CF10 en artwork_provider_test, «descarga que acaba tras clear()»:** hace `dispose()` antes, así que repite H-3 y no prueba la generación.
