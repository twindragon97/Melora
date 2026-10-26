# M27 · Sexta auditoría de seguridad del cliente (CF14, 8a1f7d0)

Sobre `git diff a18f9f64..HEAD -- MeloraClient`, 2026-10-26, de sólo lectura y sin ejecutar pruebas.
Transcrita por el orquestador.

**Veredicto: PASS.** No hay vulnerabilidades confirmadas. RA5-1 y RA5-2 quedan cerrados, y el orden
«`tokenStore.clear()` antes de cambiar de fase» sigue intacto en los cinco caminos.

## Respuestas

- **El invariante se cumple durante la ventana con bandera.**
  - Al poner la bandera, el cargador y el sincronizador se invalidan de forma síncrona: `runOnDispose`
    corre síncrono en riverpod 3.3.2.
  - Las 14 llamadas a `mergeAll`, y también `merge` y `mergeAllIfEpoch`, no hacen nada.
  - No hay otro escritor del almacén.
  - Una carga en cola obtiene `null` de `resolveUrl`, sin espera en medio. Una petición ya en la red
    termina, pero su escritura se descarta, porque la generación es anterior a `cancelPendingWrites` y el
    barrido final la vuelve a subir.
- **Tras bajar la bandera:** la invalidación, el cambio de fase y la bajada son síncronos. Los
  controladores suben su generación al cambiar la fase o en `onDispose`. Las excepciones son H1.
- **La bandera** no se puede saltar. Los cinco caminos que la ponen tienen su bajada, y no se persiste.
  Sólo puede quedarse atascada en un fallo que la app ya tenía (H2).
- **RA5-1:** cerrado.
- **RA5-2:** cerrado en el sentido de que, puesta la bandera, no sale ninguna petición nueva para A.

## Hipótesis (bajas)

- **H1, anterior a CF14:** `external_page_providers.dart:62-66` y `external_artist_rows.dart:40-57` sólo
  se protegen con `ref.mounted` / `_sequence`.
  - La referencia vieja sigue «montada» hasta el siguiente fotograma, y con la app en segundo plano eso
    puede tardar.
  - Una respuesta de A que llegue en ese hueco se fusiona en el almacén nuevo. Como el almacén no se vacía
    al iniciar sesión, pasa a la sesión de B.
  - Sin datos visibles: es catálogo compartido, y el ticket más reciente de B lo sustituye. En el peor
    caso, una petición con el ticket de A bajo el Bearer de B.
  - Remedio: una guarda de generación síncrona en esos dos, o invalidar `artworkStoreProvider` al pasar
    a `authenticated`.
- **H2, disponibilidad:** la bandera se baja en la última sentencia de `_resetToAuthRequired`, no en un
  `finally`. Si algo de `_clearUserScopedState` lanza, la bandera se queda puesta (aunque la fase también
  se queda en `authenticated`, y reiniciar la app lo arregla).
  - Remedio: `try/finally`, y/o bajarla al pasar a `authenticated`.

## Nota, fuera de las carátulas

`onSessionEnded` puede empezar un segundo cierre dentro de la ventana, porque `state.tokens` sigue puesto.
Si B entra antes de que acabe, ese cierre le echaría y borraría su token. La ventana es de milisegundos.
Se anota para una revisión futura de la reentrada en el controlador de sesión.
