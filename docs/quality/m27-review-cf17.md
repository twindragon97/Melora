# M27 · Revisión de CF17 (sólo pruebas)

`git diff a109cc7a..82a05bd -- MeloraClient`, 2026-10-26, de sólo lectura. La transcribe el orquestador.

**Veredicto: PASS.** No hay hallazgos bloqueantes ni medios. El diff sólo añade líneas a
`test/state/external_page_providers_test.dart` y `test/state/session_controller_test.dart`. No toca `lib/`.

- **R7-2:**
  - **La prueba hace lo que dice.** La respuesta de A se retiene, se cierra la sesión sin leer el proveedor,
    se libera la respuesta y la carátula no entra en el almacén.
  - **El ayudante que falla a partir de la segunda llamada no la vacía de sentido.** Sólo elimina la otra vía
    por la que la carátula podría llegar, que es una recarga.
- **R7-3:** la entrada se siembra después del cierre de sesión, así que sólo el vaciado dentro de `resume`
  puede dejar el almacén vacío.
- **Estado global:** la prueba deja `FakeSignedInSession.userId` en `null`. Es aceptable porque es la última
  del fichero y cada fichero corre en su propio isolate.

**Bajas:**
- la comprobación previa `gate.isCompleted == false` siempre es cierta;
- falta un `addTearDown` que restaure `userId`;
- a la prueba de R7-2 le falta la etiqueta `(R7-2)` en el nombre, y los imports nuevos no están en orden.
