# M27 · Séptima auditoría de seguridad del cliente (CF15–CF16)

Sobre `git diff 8a1f7d09..HEAD -- MeloraClient` (6813736 CF15, 6ec8949 CF16), 2026-10-26, de sólo lectura
y sin ejecutar pruebas. Transcrita por el orquestador.

**Veredicto: PASS.** No hay vulnerabilidades confirmadas. H1 y H2 quedan cerrados. Quedan dos notas bajas
y un hueco de pruebas, ninguno bloqueante.

## Respuestas

1. **H2 cerrado.** La bandera se baja en el `finally` de `_resetToAuthRequired`
   (`session_controller.dart:863-882`) sin tragarse la excepción. Los otros dos sitios que la bajan siguen
   en su lugar.
   **H1 cerrado.** `_startFreshArtworkStore()` se llama justo antes de las dos transiciones a
   `authenticated` (inicio de sesión `:643` y `resume` `:1195`), sin ninguna espera en medio. Al
   reconstruirse, el almacén vacía `_usage` y sube `_epoch`. Además, los dos escritores externos comparan el
   id de usuario.
2. **Ningún camino lleva entradas de A al almacén de B:**
   - el renovador y la sincronización en tiempo real llevan época;
   - los dos escritores externos comparan el usuario;
   - los demás controladores tienen sus generaciones;
   - `mergeAll` lee `state` antes de escribir.
   Además, en el servidor el ticket decide y se comprueba que su sesión siga viva
   (`media_authorization.py:141-164`).
3. **Bajar la bandera en el `finally` es el fallo correcto.** Si el reinicio lanza, A sigue en su propio
   dispositivo, con los tokens ya borrados, y B no puede entrar hasta que un reinicio salga bien. El fallo
   anterior, con la bandera atascada, se llevaba el coste a la sesión del siguiente usuario.
   Residuo de disponibilidad, anterior a este cambio: si el lanzamiento es determinista, el cierre se
   repite en cada 401 hasta reiniciar la app.
4. **A sale y vuelve a entrar: inocuo.** El ticket viejo da 401, que no pasa por `SessionInterceptor`
   (`validateStatus` lo acepta), y se renueva con el Bearer nuevo de A. Contra B lo impiden la guarda de
   usuario, la época, las generaciones y el propio servidor.

## Notas (bajas o informativas)

- **N1, entre servidores, muy baja:** la guarda compara sólo el id de usuario. Si se cambia de un servidor
  S1 a un clon S2 con el mismo UUID de usuario, una respuesta tardía de S1 podría resolverse contra S2.
  Remedio: comparar `(server.url, user.id)`.
- **N2, pruebas:** no hay prueba de la guarda de `external_page_providers.dart` ni de
  `_startFreshArtworkStore` en `resume`.
- **Pendiente desde la sexta ronda, fuera de las carátulas:** la reentrada de `onSessionEnded` durante la
  ventana del cierre.
