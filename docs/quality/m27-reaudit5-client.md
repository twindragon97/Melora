# M27 · Quinta auditoría de seguridad del cliente (CF12–CF13)

Sobre `git diff 04a458b5..HEAD -- MeloraClient` (215d8a3 CF12, a18f9f6 CF13), 2026-10-26, de sólo lectura
y sin ejecutar pruebas. Transcrita por el orquestador.

**Veredicto: PASS, con RA5-1 (baja) abierto.** RA4-1, tal como estaba enunciado, queda cerrado. El
invariante («desde que empieza el cierre, nada que descargue o escriba carátulas de A puede ejecutarse ni
construirse hasta que el disco esté limpio») **no se cumple**, porque el almacén se puede volver a llenar
durante la ventana. Lo que puede quedar son portadas de catálogo en un dispositivo compartido; ninguna
credencial.

## RA5-1 (baja): el almacén se rellena durante la ventana y el barrido final no cancela esas escrituras

La ventana va desde la invalidación síncrona de `_clearStoredCredentials` hasta `_resetToAuthRequired`, y
dentro esperan `tokenStore.clear()` y el primer barrido. En ella `state.user` y los tokens siguen siendo de A.

1. **El almacén vuelve a tener tickets de A.** Unos 13 controladores de biblioteca (favoritos, historial,
   listas, búsqueda, catálogo, descargas…) hacen `mergeAll` sin época. Su guarda (`ref.mounted &&
   generation == _generation`, p. ej. `liked_songs_controller.dart:135`) sigue valiendo en la ventana.
2. **Invalidar pronto la sincronización en tiempo real la rearma en vez de silenciarla.**
   `melora_app.dart:73` la observa y `user.id` sigue siendo A. Se reconstruye, vuelve a suscribirse al canal
   de A con la época nueva, y un `artwork.changed` o un `hello` en la ventana pasan la comprobación.
3. **Nada cancela las escrituras de la ventana.** El cargador reconstruido descarga con el Bearer de A y
   captura la generación N+1, ya subida. Ni `_clearUserScopedState` ni `_sweepArtworkDisk` la vuelven a subir:
   el barrido borra el directorio sin pasar por `ArtworkDiskCache.clear()`. Además, como invalidar es
   perezoso, el `dispose` del cargador de la ventana no corre al reiniciar.

**Probabilidad:** baja; hace falta que coincidan varias cosas en unas decenas de milisegundos.

**Remedio:**
- (a) que el barrido final suba la generación antes de borrar;
- (b) cerrar la ventana entera con una bandera de cierre síncrona y no persistida. Mientras está puesta, el
  cargador es `null`, `mergeAll` no hace nada y la sincronización no se suscribe. Respeta el orden
  `tokenStore.clear()` antes de cambiar de fase.

Hay que corregir el comentario de `_clearStoredCredentials`, que promete más de lo que hace.

## Respuestas

1. **RA4-1** está cerrado tal como estaba enunciado. El invariante no se cumple, por RA5-1. Las escrituras
   de cargas empezadas antes del cierre sí quedan cubiertas.
2. **H3-a:** cerrado.
3. **`RefreshSessionEnded`** no necesita barrido final. `resume()` sólo se llama al arrancar
   (`splash_screen.dart:51`), sin usuario, almacén, portadas ni suscripción. Si alguna vez se llamara con
   una sesión viva, habría que revisarlo.
4. **H3-b** queda confirmado fuera de M27: ninguna garantía de carátulas depende de él. En su peor caso, un
   refresco que llega después de que B entre, la biblioteca de A acabaría en el almacén de B con la época de
   B. Por eso es un asunto del ciclo de autenticación, y hay que seguirlo como problema anterior.

## CF13

Nada relevante para la seguridad: el proveedor se movió con las mismas dependencias.

## Menores

- Un `artwork/` vacío puede quedar tras el barrido; no contiene datos.
- `cancelPendingWrites()` sólo corre si la caché ya está abierta. Si no lo está, tampoco hay cargador.
