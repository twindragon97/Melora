---
description: Testing and verification rules
---
# Testing

- Every bug fix should include a regression test when practical.
- New behavior requires relevant automated tests.
- Run the narrowest useful test set first, then broader validation when warranted.
- Never claim tests passed unless they were actually executed and their exit status was successful.
- Preserve complete failure details when compressing test output.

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
