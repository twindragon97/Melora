# M27 · Cuarta auditoría de seguridad del cliente (CF10–CF11)

Sobre `git diff d1326c82..HEAD -- MeloraClient` (020f132 CF10, 04a458b CF11), 2026-10-26, de sólo lectura y
sin ejecutar pruebas. Transcrita por el orquestador.

**Veredicto: PASS con un hallazgo reabierto (RA4-1).** No hay altas ni críticas. RA3-2 queda cerrado.
RA3-1 queda cerrado para el cargador viejo, pero no para uno nuevo.

## RA4-1 (baja-media): un cargador nuevo, creado mientras el cierre espera, puede escribir el fichero de A

`session_controller.dart:866-904`. `_clearStoredCredentials` invalida el cargador L1 y sube la generación,
y luego espera `tokenStore.clear()` y los borrados del disco. Mientras tanto:

1. La sesión sigue `authenticated` y el almacén conserva los tickets de A (se invalida después, en
   `_clearUserScopedState`).
2. Las portadas montadas siguen observando `artworkLoaderProvider` (`artwork_image.dart:507`), así que
   Riverpod crea un cargador L2 sin desechar sobre la misma caché.
3. L2 lee la generación **después** de la subida, así que su comprobación nunca salta.
4. Un reintento o un montaje nuevo descarga con el Bearer de A y publica el fichero, que sobrevive en la
   sesión de B: `_clearUserScopedState` sólo invalida, no vuelve a borrar el disco.

Remedio, cualquiera de estos:
- (a) invalidar `artworkStoreProvider` antes de la primera espera (con el almacén vacío, `resolveUrl`
  devuelve `null` y no se descarga);
- (b) que el cargador sea `null` durante el cierre;
- (c) hacer el borrado final del disco después de `_resetToAuthRequired`.

Además, que `_loadOnce` capture la generación al empezar y se la pase a `write`. Prueba: reintento disparado
con `tokenStore.clear` retenido, la descarga termina y el directorio queda vacío tras el reinicio.

## RA3-2: cerrado

`renew` captura la época antes del primer lote y se detiene en el primero rechazado. `mergeAllIfEpoch`
fuerza la reconstrucción perezosa antes de comparar. Pasan por ahí el renovador y la relectura del canal.

## Hipótesis y menores

- **H3-a (baja, teórica):** la fusión síncrona de `ArtworkChangedEvent` (`artwork_realtime_sync.dart:77`)
  no mira la época. El canal se cierra de forma síncrona al invalidarse, pero `artworkRealtimeSyncProvider`
  no está en la lista de invalidación. Defensa barata: `mergeAllIfEpoch` en `_onEvent` e invalidar el
  sincronizador antes del almacén.
- **H3-b (baja-media, fuera de M27):** `onTokensRefreshed` (`session_controller.dart:270-279`) no tiene
  guarda de sesión. Un refresco que termina después de `signOut` vuelve a poner en memoria el token de acceso
  y el de refresco de A, y una petición encolada sale como A. La revocación del servidor probablemente lo
  neutraliza, pero rompe el invariante del cliente. Va como mejora aparte del ciclo de autenticación.
- **Menor:** el getter `epoch` no fuerza la reconstrucción. Falla seguro.
- **Correctos:** el vaciado de `imageCache` y `Error.throwWithStackTrace`.
