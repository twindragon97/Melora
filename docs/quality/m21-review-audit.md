# M21 · Revisión y auditoría (vincular Last.fm)

Especificación `docs/specifications/m21-lastfm-link.md` (D-288, D-289), ADR-0033 (aceptada con DM-3).

## Primera ronda (`bca877b7..0e66c6b6`)

**Servidor (code-reviewer): FAIL**, un bloqueante (B1) y una condición de cierre (B2), cinco menores.
**Cliente (code-reviewer): PASS** con cuatro menores y cuatro notas.
**Auditoría (security-auditor): PASS**, sin vulnerabilidades; un defecto funcional de severidad alta (el mismo B1).
Cifrado AES-256-GCM correcto (AAD con tabla/columna/fila/versión, nonce aleatorio, errores sin datos); el *callback*
devuelve la misma página en todos los casos y el token no llega a los registros; aislamiento y permisos mínimos
correctos; `url_launcher` sólo abre `https://www.last.fm/` con host exacto.

| Id | Origen | Hallazgo | Decisión |
|---|---|---|---|
| B1 | ambos | El `cb` apunta a la raíz del servidor (`MELORA_PUBLIC_URL`) y no a `/api/v1/integrations/lastfm/callback`: el *callback* no se ejecutaba nunca | **Arreglar** (SF1) |
| B2 | revisión | El SQL de DM-2, D-288.6, DM-3, DM-9 y los permisos del worker no se han ejecutado contra la base | **Cerrar** con T-a/T-b/T-c y un caso con el rol worker |
| S-M1 | revisión | El conflicto D-288.6 se detecta por el texto del error, no por `constraint_name` | **Arreglar** (SF2) |
| S-M2 | revisión | Carrera `start`/`confirm`: 500 y `sk` perdida por choque de PK | **Arreglar** (SF2) |
| S-M3 / A-7 | ambos | Plazo de httpx por fase, no total; la transacción podía pasar de los 30 s y perder la `sk`; sin semáforo | **Arreglar** (SF1) |
| S-M4 | revisión | Sin *backoff* con Last.fm caído: el worker reintentaba cada 5 s | **Arreglar** (SF1) |
| S-M5 | revisión | `cancel`/`unlink` avisan aunque no hubiera nada | **Arreglar** (SF2) |
| A-2 | auditoría | `MELORA_LASTFM_API_KEY` no se retira del entorno | Aceptado y documentado: la clave de API es pública (viaja en cada URL de autorización) |
| A-m | auditoría | Fila indescifrable ⇒ 500 persistente en `GET /me/integrations/lastfm` | **Arreglar** (SF2): degradar a `not_linked` con `last_failure` |
| C-1 | cliente | DELETE bien y relectura mal: tarjeta contradictoria o silencio | **Arreglar** (CF1) |
| C-2 | cliente | «Copy link» copia la URL de autorización aunque fallara otra | **Arreglar** (CF1) |
| C-3 | cliente | «Manage apps» sin estado ocupado ni aviso | **Arreglar** (CF1) |
| C-4 | cliente | Home, Perfil y Ajustes tratan `unknown` (cargando) como «no vinculado» | **Arreglar** (CF2) |
| C-5 | cliente | El repositorio acepta `error.code` anidado, que el servidor no emite | **Arreglar** (CF2) |
| C-6 / C-7 | cliente | El respaldo puede no armarse si se reconstruye ya en `pending`; no se para tras `expires_at` | **Arreglar** (CF2) |
| C-8 | cliente | Doble lectura inicial | Aceptado (inocuo) |
| A-3h | auditoría | Oráculo de tiempo del *callback* con keep-alive | Aceptado: tokens aleatorios de 32 caracteres |
| S-nota | revisión | Diseño alternativo con arrendamiento (`claimed_until`) para no retener la conexión | Anotado; no se cambia en M21 |

## Segunda ronda (arreglos `976f4d8e..6465a857`)

**Revisión (code-reviewer): PASS.** Los 13 hallazgos de la primera ronda quedan cerrados; dos menores y cuatro notas.
**Auditoría (security-auditor): PASS**, sin vulnerabilidades; tres de severidad baja (disponibilidad). El `cb` sólo sale
de `MELORA_PUBLIC_URL` validada por el operador; el conflicto D-288.6 no revela al otro usuario y `LastFmLinkIntegrityError`
ya no lleva el DETAIL de PostgreSQL.

| Id | Origen | Hallazgo | Decisión |
|---|---|---|---|
| R2-1 / L3 | ambos | Pendiente indescifrable: el worker lo reintenta cada 5 s durante 1 h; el estado guardado no coincide con el pintado | **Arreglar** (SF3a): `confirm_pending` cierra con `provider_error` |
| L1 / R2-n4,n5 | ambos | El tope de 12 s del cliente empieza tras las cabeceras: con Last.fm lento, `wait_for` vence, el hilo acaba bien y la `sk` se pierde; el usuario debe reiniciar | **Arreglar** (SF3b): tope total desde antes de la conexión, con margen bajo 15 s; corregir el comentario |
| L2 / R2-n3 | ambos | La plaza del semáforo se libera al cancelar, no al acabar el hilo: más de 4 hilos con Last.fm colgado | **Arreglar** (SF3b): liberar al terminar el hilo |
| R2-2 | revisión | «Manage apps» no cierra la hoja: el aviso y «Copy link» quedan tapados | **Arreglar** (CF3) |
| R2-n6 | revisión | El respaldo compara `expiresAt` con el reloj del cliente | Aceptado: sólo con desfase de reloj y canal caído; se recupera al volver al primer plano |

## Tercera ronda (arreglos `6465a857..d327923f`: CF3, SF3a, SF3b)

**Revisión: PASS. Auditoría: PASS.** Sin plazas filtradas ni dobles liberaciones en `_call_lastfm` (sin `await` entre
`acquire` y `add_done_callback`; `Semaphore.acquire` deshace la reserva al cancelarse en 3.12+); total ≤ 25 s < 30 s.
Un `getSession` cuyas cabeceras llegan pasados los 8 s del cliente siempre falla, nunca acaba en éxito tardío.
Integración T-c: T3 (callback, `98c78ddb`) y T4 (sondeo con el rol worker y aviso real sólo al dueño, `5fa12ef9`), sin
defectos.

| Id | Origen | Hallazgo | Decisión |
|---|---|---|---|
| R3-1 | auditoría | El ejecutor por defecto se comparte con las descargas del worker: la cola cuenta para los 15 s del servicio y no para los 8 s del cliente, así que aún cabe un éxito tardío con `sk` perdida | **Arreglar** (SF3c): ejecutor propio de 4 hilos |
| R3-2 | revisión | Antes de las cabeceras rigen los 5 s por fase (TCP+TLS+escritura+lectura ≈ 20 s): el hilo y su plaza pueden sobrevivir a los 15 s; el comentario promete ≈ 13 s | **Arreglar** (SF3d): 3 s por fase y comentario fiel |
| R3-3 | revisión | Doble toque rápido en la hoja: el segundo `pop` cierra la ruta de debajo (patrón previo, también en «Disconnect») | Anotado en `improvements.md` |
| R3-n | T4 | La prueba del filtro de dueño replica el SQL de `read_account_links` (anidada en `lifecycle.py`, no importable) | Aceptado; anotado en `improvements.md` |

## Cuarta ronda (arreglos `80081c24..31d39d3a`: SF3c, SF3d)

**Revisión: PASS. Auditoría: PASS.** R3-1 cerrado (ejecutor propio de 4 hilos con el semáforo de 4: sin cola efectiva);
R3-2 cerrado salvo el DNS, que httpx no acota (12 s antes de cabeceras, 11 s con cuerpo, bajo los 15 s del servicio).

| Id | Origen | Hallazgo | Decisión |
|---|---|---|---|
| R4-1 | ambos | Una llamada tras `shutdown()` sale como `RuntimeError` (500) y no como no disponible | **Arreglar** (SF3e) |
| R4-2 | ambos | El docstring de `shutdown` promete que un hilo colgado no retrasa la salida; el intérprete une los hilos al salir | **Arreglar** (SF3e): comentario fiel |
| R4-3 | revisión | El apagado de Last.fm es el único cierre sin guarda en el *lifespan* | **Arreglar** (SF3e) |
| R4-4 | revisión | Worker: si `LinkPoller(...)` lanza antes del `try`, ni gancho ni cierre del cliente HTTP (previo) | Aceptado: ruta de caída del proceso, sin hilos aún |
| R4-5 | revisión | Servicios de prueba sin `shutdown()`: hilos ociosos durante la batería | Anotado en `improvements.md` §36 |
| R4-6 | revisión | Lectura de 3 s: una respuesta lenta tras conceder la sesión puede perder la `sk` | Aceptado: subir la lectura acerca la suma al tope de 15 s; se revisa si aparece en uso real |
| H1/H2 | auditoría | DNS colgado retiene plazas; cabeceras a cuentagotas alargan el hilo (previos) | Aceptado: hace falta un Last.fm degradado o un MITM con certificado válido |

## Quinta ronda (`f4530bec`, SF3e)

**Revisión: PASS. Auditoría: PASS.** R4-1..R4-3 cerrados; la plaza se libera exactamente una vez en todos los caminos;
el log del apagado sólo lleva el nombre del tipo.

| Id | Origen | Hallazgo | Decisión |
|---|---|---|---|
| R5-1 | revisión | `except RuntimeError` acierta porque hoy no hay otro alcanzable; un `initializer` futuro podría esconder un `BrokenThreadPool` | Aceptado: sin `initializer`; quien lo añada debe revisar esa rama |
| R5-2 | revisión | En el worker el gancho de apagado no lleva guarda (`executor.shutdown` no lanza) | Aceptado |
| R5-3 | auditoría | Durante el apagado, una espera en curso podría recibir `CancelledError` en vez de `UNAVAILABLE` | Aceptado: no hay cola (semáforo = hilos), no falla abierto |

## Sexta y séptima ronda (tras la prueba del owner, `6318dcce..cde504e9`)

Prueba del owner con credenciales reales: vincular, cancelar, desvincular y «I've authorized» correctos, sin errores ni
secretos en los registros. Dos hallazgos suyos: el aviso de http salía en cada petición (SF4) y **Last.fm no devuelve
el navegador** en el flujo de escritorio aunque la *Callback URL* de la cuenta esté puesta (medido: la URL se queda en
`/api/auth`; documentado en `/api/desktopauth` §3). Decisión D-290: confirmar al volver a la app (CF4) y sondear cada
5 s los primeros 5 min (SF5).

**Sexta ronda (SF4, CF4, SF5): revisión PASS, auditoría PASS.** El worker atiende como mucho 10 pendientes por turno
(~2 llamadas/s a Last.fm sea cual sea el número de usuarios); la confirmación por foco usa la misma ruta limitada a
12/min.

| Id | Origen | Hallazgo | Decisión |
|---|---|---|---|
| R6-1 | revisión | En Windows cada foco hace un `POST /confirm`; > 12 alt-tabs/min agotan el cupo del botón | **Arreglado** (CF5): una cada 5 s |
| R6-2 | revisión | La confirmación silenciosa ocupa el cerrojo: una pulsación del usuario no tenía respuesta visible | **Arreglado** (CF5): la tarjeta se ve ocupada («Checking…») |
| R6-3 | ambos | Antigüedad derivada de `expires_at - TTL` con un comentario falso (la tabla sí tiene `created_at`; error del orquestador al encargarlo) | **Arreglado** (SF6) |

**Séptima ronda (SF6, CF5): revisión PASS, auditoría PASS.** `LastFmSilentCheck` no puede quedarse en `true` (el
`finally` lo apaga; al cambiar de usuario se reconstruye). Dos huecos de prueba (la de SF6 no distinguía la fórmula
vieja; faltaban regresiones de la silenciosa que lanza o cambia de usuario) se cierran en T-e.
