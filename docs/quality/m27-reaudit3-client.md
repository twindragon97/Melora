# M27 · Tercera auditoría de seguridad del cliente (CF6–CF9)

Sobre `git diff 6d4b458f..HEAD -- MeloraClient`, 2026-10-26, de sólo lectura y sin ejecutar pruebas.
Transcrita por el orquestador.

**Veredicto: PASS en seguridad.** Nada privado cruza entre usuarios, y el servidor falla cerrado. Dos
bajas confirmadas (RA3-1, RA3-2) contradicen lo que CF6 dice cerrar; se recomienda arreglarlas antes del
paquete de prueba.

**RA-1, refutado desde las fuentes:** `notifier_provider.dart:548` sólo asigna con `??=`, e
`invalidateSelf` (`element.dart:808-833`) ejecuta `runOnDispose()` de forma **síncrona** sin desmontar el
elemento.

## Confirmadas

| ID | Sev. | Dónde | Hallazgo | Remedio |
|---|---|---|---|---|
| RA3-1 | baja | `session_controller.dart:292-297, 872-887, 925-927, 1054-1056`; `artwork_provider.dart:94-101, 271` | **H-3 no está cerrado: la ventana se ha movido.** Todos los cierres esperan el borrado del disco **antes** de invalidar el cargador, así que una descarga que termine entretanto aún escribe, y `write` recrea el directorio. Además `_isDisposed` se mira una vez, antes de varias esperas. En Windows, un borrado recursivo que choque con un temporal abierto puede fallar en silencio (inferido). Los bytes son catálogo, pero los nombres revelan qué miró A, contra D-249 | Invalidar cargador y renovador **antes** del borrado, y/o una generación en `ArtworkDiskCache` que `clear()` incrementa y `write` revisa antes de `rename`; prueba que mantenga una descarga abierta durante el cierre |
| RA3-2 | baja | `artwork_ticket_renewer.dart:76-96`; `artwork_tickets.dart` (`_onRenewed`) | Un lote de renovación en vuelo al cerrar sesión se fusiona en el almacén ya reiniciado (la fusión ocurre dentro de `renew`, y el almacén sobrevive). B hereda la URL con el ticket de A. Si el `POST /auth/logout` de A falló, el ticket sigue vivo hasta 24 h y las peticiones de portada de B se autorizan **como A** (`media_authorization.py:141-164`): actividad y límite atribuidos a A, sin bytes privados. Ventana estrecha | Capturar una generación de sesión o almacén antes de la petición y descartar el resultado si cambió; prueba: renovación en vuelo, salir, entrar como B, completar, el almacén de B no la contiene |

## Estado anterior

- **H-2:** cerrado para lo encolado; lo que ya está en vuelo es RA3-2.
- **`imageCache` al cerrar sesión (R-L1):** no se limpia. Informativa o baja: la clave no lleva usuario ni
  ticket, y un acierto da a B los bytes que descargaría igual. Por coherencia con D-249 se recomienda
  `imageCache.clear()` y `clearLiveImages()` en `_clearUserScopedState`.

## Volumen de peticiones

- **El camino del 401 está acotado (CF8):** una renovación, y un segundo 401 es definitivo.
- **CF7 añade peticiones sólo en fallos.** `_holds` sólo retiene `Pending` y `RateLimited`, y
  `ArtworkUnavailable` nunca se fusiona en el almacén. Una portada `available` sin bytes cuesta un 404 en
  cada remontaje, y un fallo genérico hasta 3. Baja; es lo mismo que hace `NetworkImage`.
- Remedio opcional: retención negativa corta para `ArtworkFailed`/`ArtworkUnauthorized`, o fusionar
  `unavailable` en el almacén.

## Hipótesis

- **H3-a:** `artwork_realtime_sync.dart:100` tiene la misma forma que RA3-2 con un `artwork.changed` tardío.
- **H3-b:** una petición encolada en `SessionInterceptor` tras un refresco en curso al cerrar sesión podría
  salir con el Bearer de B. Es anterior al diff.
