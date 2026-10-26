# M27 · Re-auditoría de seguridad de los arreglos

Sobre `git diff abc14b84..6d4b458f` (sin el commit de documentación `cadb10d2`), hecha el 2026-10-26, de sólo
lectura. El agente auditor no tiene escritura; el orquestador transcribe su informe.

**Veredicto: PASS en seguridad, con un arreglo funcional obligatorio antes del paquete de prueba (RA-1).**
Ningún arreglo abre una forma de saltarse la autenticación, leer datos de otro usuario, alcanzar hosts
internos, salirse de una ruta o filtrar un secreto.

## Confirmado

| ID | Sev. | Dónde | Hallazgo | Remedio |
|---|---|---|---|---|
| RA-1 | **media (funcional)**, info (seguridad) | `state/session_controller.dart:828`; `state/artwork_providers.dart` (`artworkLoaderProvider` con `ref.read(artworkStoreProvider.notifier)`); `data/api/artwork_tickets.dart:147-152` | CF2 invalida `artworkStoreProvider`. En riverpod 3.3.2 eso **recrea el Notifier** (CHANGELOG 3.0), y el viejo lanza `UnmountedRefException` al tocar `state`. El cargador y el repositorio de tickets guardan el viejo por `ref.read` y no se reconstruyen al cerrar sesión. Tras cerrar sesión y entrar en el mismo proceso, `resolveUrl` → `store.lookup` lanza en cada portada y toda fusión de renovación (CF5 y `artwork_realtime_sync.dart:100`) también. Falla cerrado: nada de A sale con el Bearer de B. El comentario de `artwork_store.dart` («un notifier puede sobrevivir a invalidate») es falso en esta versión. La prueba de CF2 no lo puede ver. Confirmado leyendo las fuentes, no ejecutado | `ref.watch(artworkStoreProvider.notifier)` en ambos, o invalidarlos junto al almacén; prueba de regresión: salir, entrar, una portada carga y una renovación fusiona; corregir el comentario |

## Comprobado y correcto

- **F1:** `fec0::/10` denegado para cada candidata, también las embebidas (mapeada, 6to4, Teredo, NAT64), con prueba de `fec0::1`.
- **F2:** el `UPDATE` es condicional y transiciona una vez; `filecmp.cmp(shallow=False)`.
- **F3:** `_pending` topado a 500; el bucle sobrevive y relanza `CancelledError`.
- **F4:** mide, `make_room` una vez, remide; si la base falla no guarda pero sirve. La expulsión LRU usa `SKIP LOCKED`.
- **F5:** el hueco se libera desde el callback del futuro; el retraso de desarrollo es 0 fuera de desarrollo.
- **CF1:** sin canal, 3 intentos como mucho; con canal, un respaldo; `unavailable` es definitivo.
- **CF2:** todo `tokenStore.clear()` pasa por `_clearStoredCredentials` (291, 866, 919, 1048, 1137), salvo RA-1.
- **CF3:** la regex se aplica en el handshake y `isValidKey` en lectura y escritura, antes de `resolveUrl`. Ningún borrado toma una clave.
- **CF4:** errores capturados por pasada y por fichero.
- **CF5:** el 401 de carátula no llega a `SessionInterceptor` (`validateStatus` lo acepta todo); la renovación sí pasa por él, como debe.
- **`resolveArtworkUrl`:** sin cambios, sigue comparando esquema, host y puerto.

## Avalancha (CF1 + CF5 frente a 600/min por sesión)

- El cargador limita a 6 peticiones a la vez, serializadas por portada, y respeta `Retry-After` con un tope de 5 min.
- Una portada hace como mucho 3 peticiones de bytes.
- Las renovaciones van a `/media/tickets`, no a la ruta de bytes.
- Para llegar al límite hacen falta unas 200 portadas nunca vistas en un minuto, y aun así sólo salen 429 baratos que cada portada respeta, sin bucles. Es un asunto de experiencia, no de seguridad.

## Hipótesis (bajas, sin confirmar)

| ID | Hipótesis | Remedio |
|---|---|---|
| H-1 | La renovación reactiva por 401 no tiene enfriamiento por id, y el «una vez» es estado del widget que se pierde al reciclar la fila. `POST /media/tickets` no tiene límite de ritmo | Enfriamiento también en el camino reactivo y/o límite por sesión en el servidor |
| H-2 | El renovador no se invalida al cerrar sesión; un lote de los últimos 200 ms sale tras el cierre (401 inofensivo) y `_lastProactive` crece sin tope | Invalidarlo en `_clearUserScopedState` |
| H-3 | Una carga en vuelo al cerrar sesión puede terminar tras `clear()` y recrear un fichero. Es catálogo compartido, sin bytes privados, pero va contra D-249 | Generación de caché comprobada antes de escribir, o reconstruir el cargador al cerrar sesión |
| H-4 | Con el presupuesto lleno, 600 derivados distintos por minuto pueden provocar expulsiones LRU repetidas, acotado por el límite de ritmo y `SKIP LOCKED` | Aceptar; ver también H1 de `m27-rereview-server.md` |

## Cierre (orquestador, 2026-10-26)

- **RA-1 / N2: refutado por medición.** En riverpod 3.3.2 `invalidate` vuelve a ejecutar `build` sobre **la misma** instancia del Notifier (`notifier_provider.dart:548`, `classListenable.result ??=`); la línea del CHANGELOG se refiere a la eliminación del elemento. Medido en prueba: `identical(antes, después)` es `true` tras `onSessionEnded()`. CF6 añade de todos modos la prueba de regresión salir → entrar → carga y fusión.
- **H-2 y H-3: confirmados y arreglados en CF6** (se invalidan el renovador y el cargador al cerrar sesión; un cargador desechado no escribe en disco), con su rojo visto.
