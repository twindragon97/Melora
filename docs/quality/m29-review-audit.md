# M29 · Revisión y auditoría

Base del diff: `827304d7`. Sólo cliente. Lectura de código salvo donde se dice medido. Regla: `.claude/rules/milestone-gates.md`.

## Rondas

| # | Alcance | Revisión | Auditoría | Arreglos |
|---|---|---|---|---|
| 1 | P0 a P12b, T-a, P7c | **FAIL** (núcleo y datos locales) | **FAIL**, sin explotación desde la interfaz | CF-11 `c47c51c1`, CF-12 `2badda0c`, CF-13 `9ba48347` |
| 2 | CF-11 a CF-13 | **FAIL**, medio | PASS con dos bajos | CF-14 `7f27b671` |
| 3 | CF-14 | **FAIL**, regresión | PASS | CF-15 `fbf67b96`, CF-16 `17e4f07f` |
| 4 | CF-15 y CF-16 | **FAIL**, dos medios | PASS | CF-17 `7e040baf` |
| 5 | CF-17 | PASS | PASS | Observación a `improvements.md` §40 |
| 6 | CF-18 `02a1b149`, hallado en E2 sobre la app real | PASS con un bajo (a §40) | PASS con un bajo (registrar sólo el tipo, aplicado) | Ver «Hallado al probar» |

**R0 (un mismo usuario no pierde refresco, reintento, cierre ni reapertura):** limpia en las rondas 2, 3 y 4. La ronda 1 halló un fallo
real, cerrado en CF-11.

**Medido:** cliente 3458 pruebas y análisis limpio tras CF-18. El servidor no cambia. Pruebas de punta a punta con controlador,
interceptor y repositorio reales en `test/state/session_end_to_end_test.dart`.

## Hallado fuera de la lista inicial

- **R-C5 sin cumplir desde M4:** si el servidor terminaba la sesión, nada navegaba al login. Cerrado en CF-16.
- **T-a midió** que un token que rota al guardar la credencial se perdía. Cerrado en P7c y CF-11.
- **`artwork_provider_test` era inestable** (fallaba 1 de 5 baterías). Cerrado en `769b65d8`.
- **`artwork_end_to_end_test` falló dos veces** en baterías completas. Sin reproducir en 8 + 18 + 10 pasadas: sin causa conocida.

## Hallado al probar la app real

- **E2 falló en debug (CF-18).** `SessionController` leía `artworkDiskCacheProvider`, descendiente suyo, con su propio `Ref`, y Riverpod lanza
  `CircularDependencyError` sólo en debug. El cierre se cortaba antes de llegar al login: la app seguía sonando y recibiendo 401. El código
  es de M27. No se veía porque nada llevaba al login hasta CF-16, y porque las pruebas sustituían la caché sin esa dependencia.
- **Dos pruebas de historial fallaban en la última hora del día** si había un cambio de hora en los 20 días anteriores: restaban horas, no
  días. Medido a las 23:48 del 2026-10-30. Era la prueba, no la app.
- **Sin probar en release:** todo lo medido sobre la app real es en modo debug.

## Abierto, con su motivo

En `docs/improvements.md` §40.
