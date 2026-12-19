---
description: Testing and verification rules
---
# Testing

- Every bug fix should include a regression test when practical.
- New behavior requires relevant automated tests.
- Run the narrowest useful test set first, then broader validation when warranted.
- Never claim tests passed unless they were actually executed and their exit status was successful.
- Preserve complete failure details when compressing test output.

## Batería por pieza y batería completa (2026-12-19, decisión del owner)

> *«para los cachitos de los milestones yo crearía una batería específica para estos cachos. Y al finalizar todo,
> cuando esté ya el milestone por terminar, ejecutaría la batería en full»*

La batería de integración completa tarda ya **unas 2 horas**, y correrla tras cada pieza frenaba el desarrollo.

- **Tras cada pieza** se corre su **batería de pieza**: unidad+arquitectura completas (≈5-10 min) y, de integración,
  los ficheros que la pieza toca **más los que importan o ejercen los módulos cambiados** (`grep -l "<módulo>"
  tests/integration`). El encargo los lista explícitamente; el orquestador puede ampliarlos.
- Si la pieza añade una **migración**: además todos los `test_migration_*.py`, `test_owner_bootstrap.py` y
  `test_backup_snapshot_readers.py` (ver `server.md`).
- La **batería completa** se corre **una vez, al cerrar el milestone**, cuando todo está desarrollado, revisado y
  auditado y **antes** del paquete de prueba del owner. Sola, como siempre. Un rojo ahí reabre la pieza culpable y
  su arreglo vuelve a pasar por revisión.
- Excepción que justifica correrla antes: un cambio transversal (fixtures compartidas, `conftest.py`, el esquema de
  tablas que muchas pruebas truncan). Se dice en el informe por qué.

## Un recuento de verdes también puede mentir (2026-11-26, medido)

`exit code 0` ya nos ha mentido cinco veces, y de ahí viene la regla de **leer la línea de resumen de pytest**. Pero
la línea de resumen tampoco basta por sí sola: medido hoy, al provocar un rojo previo, un `KeyboardInterrupt`
**abortó la sesión de pytest** y la última línea decía **`22 passed`**. Era verdad y era inútil: las pruebas
restantes de ese fichero **no llegaron a correr**.

Así que al informar un recuento hay que comprobar que la sesión **llegó al final**:

- Que no haya un bloque `!!!! KeyboardInterrupt !!!!`, `!!!! stopping after N failures !!!!` ni un `INTERNALERROR`
  por encima del resumen.
- Que el recuento **cuadre** con lo que se esperaba recoger. Un número **menor** de lo habitual sin ninguna roja es
  la señal de que la sesión se cortó, no de que todo esté bien.
- Si se ejecuta un fichero suelto y luego la batería, que los dos números sean coherentes entre sí.

**Y la forma correcta de ver en rojo una prueba que espera `SystemExit` o una interrupción:** aislarla
(`pytest <ruta>::<nombre>`), porque si se escapa corta el resto de la sesión y el recuento que salga no describe
nada.

## Una batería en segundo plano que se mata también informa `exit code 0` (2026-11-26, medido)

Sexta vez que `exit code 0` miente, y la provoqué yo. Lancé la batería de integración en segundo plano, llevaba 48
minutos sin terminar, la **maté**, y el aviso de la tarea dijo **«completed (exit code 0)»**. El fichero de salida
tenía 961 bytes y la última línea era `[ 34%]`.

**Por qué pasa:** el código de salida que se informa es el de la **tubería** (`… | tail -8`), no el de pytest. Un
`tail` que recibe una entrada cortada termina **bien**. Así que una batería matada, caída o cortada se presenta
igual que una que pasó.

**La señal que no falla, y es la única:** **no hay línea de resumen.** Ni `N passed`, ni `N failed`, ni
`== short test summary info ==`. Si la salida acaba en una fila de puntos o en un porcentaje, **no hay medición**,
diga lo que diga el código de salida. Nunca se informa un verde cuya línea de resumen no se ha leído.

**Y la causa de fondo, que es de método:** no estaba colgada, estaba **lenta** — iba por el 34% — porque pasé la
tarde **apilando baterías de unidad** contra el mismo clúster mientras ella corría. Las baterías de integración
hacen `TRUNCATE` y abren conexiones; con otras encima, se degradan ellas y degradan a las demás (es también lo que
hace aparecer la roja inestable de `test_artwork_fetch_step2`). **La batería de integración se corre sola**, y si
hace falta medirla con otra cosa en marcha, se dice en el informe que la medición está contaminada.

## Un `pytest.raises` pelado puede salir verde por el motivo equivocado (2026-11-30, medido)

La batería de integración completa tumbó tres pruebas mías que **pasaban solas**. La causa era la base compartida, y
eso ya lo cubre `agent-boundaries.md`. Lo que esta vez enseñó algo nuevo es **la cuarta prueba del mismo fichero: la
que seguía verde**.

Comprobaba que una importación con el MAC **forjado** se rechaza, con un `pytest.raises(JournalImportError)` **sin
`match`**. Y se rechazaba, sí — pero **por otro motivo**: el espejo no contiguo la tumbaba antes de llegar a mirar el
MAC. O sea que la prueba no medía lo que su nombre dice, y habría seguido verde aunque la comprobación del MAC
desapareciera del código.

**Regla:** una prueba que afirma que algo **se niega** lleva `match` (o comprueba el código de error), siempre que el
mismo tipo de excepción pueda venir de más de un sitio — que es casi siempre en las validaciones encadenadas de este
proyecto. Sin `match`, «se negó» sólo demuestra que **algo** falló.

**Y el corolario del método:** la prueba que se puso roja me avisó; la que estaba mal **no**. Así que cuando la
batería tumba una prueba por un problema de la base compartida, **hay que mirar también las vecinas que siguen
verdes** en ese mismo estado, porque el estado que tumba a una puede estar sosteniendo a otra.
