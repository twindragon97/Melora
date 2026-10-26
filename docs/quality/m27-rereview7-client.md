# M27 · Séptima re-revisión del cliente (CF15–CF16)

Alcance: `git diff 8a1f7d09..HEAD -- MeloraClient` (6813736 CF15, 6ec8949 CF16). Revisión de sólo lectura,
hecha el 2026-10-26. La transcribe el orquestador. La batería (2668 en verde) y `analyze` limpio son
medición suya.

**Veredicto: PASS.** R6-1, R6-2, R6-3, H2 y H1 quedan cerrados, y las cinco pruebas nuevas discriminan.
Quedan cuatro hallazgos bajos, ninguno bloqueante.

## Respuestas

- **Errores en el `finally`.** Bajar la bandera es lo correcto. Si el reinicio lanza, B no ha podido entrar,
  y dejar la bandera puesta dejaría a A sin carátulas sin forma de salir. El estado a medias que queda
  (`authenticated` como A tras un cierre de sesión en el servidor) ya existía antes. Es R7-1.
- **Invalidar el almacén al iniciar sesión.**
  - No compite con el arranque, porque `_loadBootstrap` no fusiona carátulas y `user` sigue en `null`.
  - No pierde las primeras fusiones de B, porque la reconstrucción es perezosa y ocurre antes de la primera.
  - Va **antes** del cambio de fase, que es el orden correcto: así la sincronización se suscribe con la época
    nueva.
- **A sale y vuelve a entrar.**
  - Un ticket viejo no sustituye a uno más reciente (`_isNotOlder`).
  - Si entra, el 401 no llega a `SessionInterceptor` y se renueva una vez.
  - Cuesta una petición y no se filtra nada.

## Hallazgos

| Sev. | ID | Ubicación | Hallazgo | Remedio |
|---|---|---|---|---|
| Baja | R7-1 | `session_controller.dart:863-882` | Si un paso de limpieza lanza, el cliente queda `authenticated` como A con tokens en memoria tras cerrar sesión en el servidor. Es anterior; la prueba H2 no fija la fase | Asignar el estado `authRequired` en el `finally` o proteger cada paso; fijar la fase en la prueba |
| Baja | R7-2 | `external_page_providers.dart:63-71` | La guarda `requesterId` no tiene prueba propia | Prueba como la de las filas de artista, con su rojo |
| Baja | R7-3 | `session_controller.dart:1195` | `_startFreshArtworkStore()` en `resume` no tiene prueba | Fusionar antes de `resume` → `RefreshSuccess` y comprobar el almacén vacío |
| Baja (residuo) | R7-4 | `liked_songs_controller.dart:150-154`, `download_sync_store.dart:360-363` y similares | Un controlador invalidado sigue «montado» hasta que B lo lee, y una respuesta de A que sobreviva a todo el inicio de sesión de B puede fusionar tickets de A. Acotado: el ticket es de una sesión cerrada (401 y renovación) y las carátulas son catálogo | Aceptarlo como residuo documentado, o extender la guarda/época a esos sitios |

**Pregunta abierta:** CF16 descartó `ref.listen` porque no llegaba de forma síncrona. Sin embargo,
`external_album_live_rows.dart:79-83` y `server_catalog_controller.dart:527-533` usan ese mismo mecanismo.
La diferencia probable es que `ExternalArtistRows` observa `user?.id` con `ref.watch` y por eso está sucio.
