# M22 · Revisión y auditoría

Base del diff: `ff31d482`. Sólo lectura de código salvo donde se dice medido. Regla: `.claude/rules/milestone-gates.md`.

## Rondas

| # | Alcance | Revisión | Auditoría | Arreglos |
|---|---|---|---|---|
| 1 | Servidor | PASS, parte 1 y parte 2, con hallazgos bajos | PASS, con hallazgos bajos | SF-A `2cc508ec`, SF-B `4e018cab` |
| 1 | Cliente | **FAIL** | PASS, un hallazgo bajo | CF-1 `e788d103`, CF-2 `1587644e`, CF-4 `00268742` |
| 2 | SF-A, SF-B, CF-1, CF-2 | PASS con bajos | PASS | CF-3 `e7e0de1f` |
| 3 | CF-3 | PASS con bajos | Junto con la ronda 4 | Comentario `555d3d8f` |
| 4 | CF-4 | **FAIL** | **FAIL** | CF-5 `43ac72c3`, CF-6 `34980df1`, CF-7 `5a23e42a` (D-297) |
| 5 | Sesión: CF-4 a CF-7 | **FAIL** | **FAIL** | D-298: CF-8 `40eb756b` |
| 6 | CF-8 | PASS con hallazgos | **FAIL** parcial | CF-9 `2b037a2b` |
| 7 | CF-9 | PASS | **FAIL** en `resume` | CF-10 `db0c9097` |
| 8 | CF-10 | PASS | PASS | Observaciones a §39 |

Batería medida: integración 1801 pasadas y 1 omitida sobre `4e018cab`; el servidor no ha cambiado después. Cliente 3312
sobre `db0c9097`.

## Cierre de D-298

**Cerrados:** F1, F2, M1 y M2, en `signIn`, `refreshActiveSessions`, `resume`, `changeServer` y `onSessionEnded`. La última
ronda de revisión y de auditoría da PASS.

**Fuera de D-298, en `improvements.md` §39:** la captura de la época en `resume` va tras `connect`, que además no comprueba la
suya. Exige diseño propio. Hoy no se alcanza: `resume` sólo se llama desde el splash, sin controles, y `changeServer` sólo
desde login y Perfil. Un camino nuevo a `resume` lo vuelve bloqueante.

## Sesión del cliente: hallazgos

Defectos anteriores a M22. M22 hizo más alcanzable uno de ellos: `POST /me/now-playing` sale en cada pista. Dos informes
independientes coinciden en el núcleo. El orden de evaluación de F1 está medido; lo demás sale de leer el código.

| Id | Dónde | Qué pasa |
|---|---|---|
| **F1** | `session_controller.dart` `signIn`, `refreshActiveSessions`, `resume` | `state = state.copyWith(x: await …)` lee `state` antes del `await`: una respuesta tardía restaura la sesión de A tras cambiar de servidor. Con un servidor malicioso, puede acabar enviándole el refresh token de B |
| **F2 / A1** | `signIn`; `login_screen.dart:222-230` | Sin comprobar la época tras `login` y `bootstrap`; `state.server ?? server`; «Change server» sin bloquear al enviar. El Bearer de A puede salir hacia otro servidor, y la credencial olvidada vuelve al almacén |
| **M1 / F6** | `_clearStoredCredentials` | La época sube después de borrar: un refresco en ese hueco reescribe la credencial |
| **M2** | `onSessionEnded` | Su continuación tras el `await` no mira la época: puede pisar `changeServer` o expulsar a B |
| F3 / M3 | `connect`, `signIn` | B sin recordar deja la credencial de A; entrar por `connect` no aplica D-297; una escritura a medias mezcla token e información de reanudación |
| F4 | `token_store.dart:213-225` | `clear()` se traga los errores: «olvidar» puede no ocurrir sin que nadie lo sepa. La rama de fallo de CF-7 sólo se alcanza con dobles |
| F7 | `session_interceptor.dart` | El Bearer no está atado al origen del servidor actual. Hipótesis, candidata `listen_outbox.dart:250-253` |
| F5, F8, B1 a B6 | Varios | Ventanas estrechas; `copyWith(x: null)` no borra, igual que el `errorMessage` de `session_controller.dart:330` |

**Sigue en pie:** un mismo usuario no pierde refresco, reintento ni cierre de sesión (las dos últimas revisiones). Lo
que CF-7 dijo de «termina a los 2 s» es a medias: `.timeout` deja de esperar, pero no aborta la petición.

## Aceptado sin cambio, con su motivo

| Qué | Motivo |
|---|---|
| Primera canción tras abrir la app sin Now Playing si el vínculo aún es `unknown` | DM-19: lo desconocido no envía. El scrobble sale igual |
| Salto de canción en menos de 2 s: el perfil puede seguir mostrando la anterior | ADR-0034 §2, aceptado |
| Barrido de love sin tope de 10 intentos | Repetir es inocuo (M9 a M11) y la ventana de 14 días lo acota; medido en T-d |
| Un 29 concurrente se borra si la sonda sale bien | Se recupera con el siguiente 29 |
| Reintento concurrente con una pausa | Una petición de más, que vuelve a pausar |
| 26 y 10 en escritura paran la instancia sin sonda | Dependen de la clave de API; `clear-stop` levanta el 26; 26 no se reintenta `[OFICIAL]` |
| Sesión privada aplicada sólo en el cliente | El servidor no recibe nada de ella; CU-1 lo cubre |
| Lectura adelantada por otra que ya aplicó devuelve `false` | Sólo con servidor antiguo y una carrera estrecha; frase genérica |
| Desvincular desde otro dispositivo deja los recientes hasta la lectura nueva | Son datos del mismo usuario |
| Cap de `pending` por usuario en el outbox | `improvements.md`: el envío ya va a 1 petición por segundo |
| `Try again` activo durante una confirmación silenciosa | Inocuo |

## Cierre

**APROBADO por el owner el 2026-10-30 (D-299)** sobre `84010285`. Ningún código cambió entre la última ronda de revisión y
auditoría y el APROBADO. M14 medido: error 9.
