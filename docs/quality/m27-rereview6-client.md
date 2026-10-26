# M27 · Sexta re-revisión del cliente (CF14, 8a1f7d0)

Alcance: `git diff a18f9f64..HEAD -- MeloraClient`, sólo CF14. Revisión de sólo lectura, 2026-10-26.
Transcrita por el orquestador porque el revisor no tenía escritura. La batería (2663 en verde) y `analyze`
sin avisos los midió el orquestador sobre 8a1f7d0.

**Veredicto: BLOCK (media, sólo de pruebas).** No hay ningún camino en producción por el que A vuelva a
entrar en el almacén o en el disco, ni ninguno que deje la bandera puesta. El bloqueo es porque nada prueba
la bajada de la bandera en el cierre más frecuente: `resume` → `RefreshSessionEnded`, la caducidad a los
90 días.

## Hallazgos

| Sev. | Ubicación | Hallazgo | Remedio |
|---|---|---|---|
| **Media (R6-1)** | `session_controller.dart`, `resume`, caso `RefreshSessionEnded`; prueba «un 401 borra la credencial…» (~l.2134) | Es el único sitio que baja la bandera fuera de `_resetToAuthRequired`, y ninguna prueba lo discrimina. Sin esa línea, la batería sigue en verde y, tras una caducidad, B entra con la bandera puesta: sin carátulas y sin error visible | Comprobar `sessionEndingProvider` en `false` y, mejor, iniciar sesión después y ver que hay cargador y que `merge` surte efecto. Verla en rojo quitando la línea |
| Baja (R6-2) | `_clearStoredCredentials`, `catch` de `tokenStore.clear()` | No hay prueba de la bajada cuando `clear()` lanza | `TokenStore` cuyo `clear()` lance: la excepción se propaga y la bandera queda en `false` |
| Baja (R6-3) | Cabecera de `session_ending.dart` y comentario de `_clearStoredCredentials` | Enumeran quién baja la bandera y omiten `resume` | Completar las dos listas |
| Info (R6-4) | `ArtworkLoader._loadOnce` | Una carga que ya esperaba `client.fetch` termina su petición con el Bearer de A. Su escritura está muerta (generación anterior al `cancelPendingWrites()` síncrono). Es residuo anterior y no evitable en el cliente; no se reabre | — |
| Info (R6-5) | `ArtworkDiskCache.write` | El `rename` y el `delete(recursive)` del barrido final pueden cruzarse en el sistema operativo. La ventana es mínima y anterior a CF14 | — |

## Lo que se intentó romper

- **Tras bajar la bandera:** `user` es `null` y el almacén está vacío, todo en síncrono. `cancelPendingWrites()`
  va en la misma microtarea que la bajada. Cada escritor del almacén tiene además su propia guarda
  (generación, invalidación o `ref.mounted` en los `autoDispose`).
- **Cargas en vuelo:** su escritura se descarta, pero la petición termina (R6-4).
- **`merge`:** es `mergeAll` con un elemento, y `mergeAllIfEpoch` delega en `mergeAll`. Nada se lo salta.
- **Bandera atascada:** no según el código. Entre el `set(true)` y la bajada sólo hay invalidaciones
  síncronas, `tokenStore.clear()` con `catch` y `rethrow`, y un barrido que lo captura todo. `changeServer` no
  la pone, y dos cierres concurrentes son inocuos. El riesgo es de regresión sin prueba (R6-1, R6-2).
- **`watch`/`read`:** el cargador y el sincronizador observan la bandera con `ref.watch` y se reconstruyen al
  bajar; el almacén y el renovador la leen en el momento.
- **Pruebas:** las de CF14 discriminan. Sin cubrir: la bajada en `resume`, el `catch` y la guarda del
  renovador (redundante en la práctica).

**Para cerrar:** con R6-1 resuelto, una aserción con su rojo pegado, el veredicto pasa a PASS. R6-2 y R6-3
caben en el mismo commit.
