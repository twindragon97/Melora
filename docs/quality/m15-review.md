# M15 · Revisión y auditoría

## D1 · Diseño: ADR-0028 (2026-10-21)

**Revisión de diseño: BLOCK. Auditoría de diseño: BLOCK.** Todo se corrige en el ADR sin
rediseño; las tres decisiones de producto que salieron las tomó el owner (D-233 a D-235).

| id | origen | sev. | hallazgo | decisión |
|---|---|---|---|---|
| D1-R-H1 | rev. | alta | interbloqueo reclamación ↔ «Pause all»: la reclamación toma la clave 10 (disparador de 0034) y luego la fila `user_scheduler_state`; la pausa, al revés | ADR: orden total clave 4 → fila del planificador → filas uss → fila del job → clave 10; caso en el arnés |
| D1-R-H2 | rev. | alta | `job_attempt` se escribe fuera de la transacción de la reclamación: I6, I16 e I4 no distinguen un fallo real | ADR: el intento (o una marca `claimed_at`) se escribe dentro de `melora_claim_jobs`; los invariantes se afirman sobre ella |
| D1-A-H1 | aud. | media-alta | `melora_scheduler_report` no está atado al job ni a la lease: se puede frenar o desfrenar a voluntad, y un informe repetido escala dos veces | ADR: `p_worker_id`, job en `downloading`/`validating` con `locked_by` y lease viva, un informe por intento; enmienda de ADR-0003 |
| D1-A-H2 | aud. | media-alta | un usuario puede frenar la instancia a propósito (racha de «unavailable» con reintentos) y la escalada no decae | ADR: la racha no cuenta reintentos de algo ya `NOT_FOUND`, exige ≥2 usuarios distintos y frena a nivel base; `brake_level` decae con el tiempo; evento de salud para el admin |
| D1-A-H3 | aud. | media | una transacción abierta con la clave 4 retiene a todos | ADR: `idle_in_transaction_session_timeout` y `statement_timeout` para `melora_worker`; reclamación en transacción corta; sin E/S tras el informe |
| D1-A-H4 | aud. | media | rotate/pause/resume sin límite de ritmo; reescriben muchas filas y toman la clave 10 global | ADR: limitador por usuario; pause/resume y rotar el primero no escriben nada |
| D1-A-H5 | aud. | baja-media | la pausa propia revela que un job es compartido | **D-233**: se proyecta «Paused by you» |
| D1-A-H6/H7 | aud. | baja | argumentos de `melora_claim_jobs` sin validar; orden de errores de `rotate` puede revelar jobs ajenos | ADR: validar rangos; propiedad primero ⇒ 404 siempre |
| D1-R-M1..M5 | rev. | media | elegido y cobrado de sentencias distintas; «job elegible» del anclaje; un evento escala dos veces; `lock_timeout` sin tratar en el worker; reloj de la base frente al del worker | ADR: CTE `FOR SHARE` y cobro a ese conjunto; definir A; absorber señales durante el freno; 55P03/40P01 = vacío y reintentar; `next_attempt_at` lo escribe la base |
| D1-R-M6 | rev. | media | una solicitud nueva durante la pausa propia nace `paused` | **D-234**: arranca |
| D1-R-M7, M8, L1..L9 | rev. | media/baja | cancelar una suelta que está en un lote; arnés sin repartir en piezas; aserciones que faltan; identidad de rotar sin escritura; envejecimiento de lotes frente a sueltas; `weight` sin escritor; fila uss obligatoria; centinela; freno y lo que ya descarga | ADR; L8 ⇒ **D-235** |
| D1-A-X1..X6 | aud. | hipótesis | vídeo elegido que dispara el freno de una vez; texto del vídeo en stderr; envejecimiento frente al tope; usuario sin fila uss; ¿`melora_owner` superusuario?; `RAISE` con datos de usuario | ADR: buscar sólo en líneas `ERROR:`/`HTTP Error NNN:`; tope también para envejecidos; invariante de fila; comprobar el rol; `RAISE` sin datos de usuario; X1 se mide en el paquete |

## D2 · Re-cierre del diseño: ADR-0028 corregido (`0237917`, 2026-10-21)

**Re-revisión: BLOCK acotado. Re-auditoría: BLOCK acotado.** D1 cerrado salvo A-H1, que vuelve en
D2-1/D2-2. Lo de las filas «a corregir en el ADR» bloquea la especificación; lo de «en la spec» no.

| id | origen | sev. | hallazgo | decisión |
|---|---|---|---|---|
| D2-1 | rev. | alta | con varios slots por proceso todos comparten `worker_id`: el informe y el cierre de un slot cuya lease venció pueden gastar el informe del intento nuevo del otro slot y cerrarlo con su resultado; el intento nuevo queda abierto para siempre | ADR: `p_attempt_no` en `melora_scheduler_report` (`attempt_no = p_attempt_no AND ended_at IS NULL`) y la misma condición en las sentencias de cierre; prueba específica con el slot viejo vivo; firma en la enmienda de ADR-0003 |
| D2-2 | rev. + aud. | alta | `melora_worker` conserva `UPDATE` de tabla entera sobre `job_attempt` y `acquisition_job`: puede reescribir `scheduler_outcome`, `started_at`, `locked_by`, `lease_expires_at`, `error_class`, que son las ataduras de A-H1 | ADR: `UPDATE` por columnas, sólo las de resultado (comprobar reaper y M19); revisar `acquisition_job` igual |
| D2-3 | rev. | media | el anclaje escribe filas `user_scheduler_state` con la clave 4 y sin `NOWAIT`, antes de las solicitudes: invierte el orden de §2.5 y espera con la clave 4 | ADR: `FOR UPDATE SKIP LOCKED` en el anclaje (ese usuario no se re-ancla esa vez) y §2.5 lo nombra |
| D2-4 | rev. | media | D-236 puede olvidar la escalada con el freno aún activo (con la fixture de I17 rompe la recuperación) | ADR: olvidar sólo con `brake_until ≤ t`, contando la hora desde el fin del freno |
| D2-5 | aud. | media | un solo usuario puede frenar la instancia una y otra vez con `rate_limited`/`bot_check` (vídeo que siempre da 403 + «Try again» reinicia los intentos); la frase de Consequences sobre la cota es falsa | ADR: la exclusión por job también para `rate_limited`/`bot_check` (un job que ya dio señal dentro de `brake_decay_s` frena sólo a nivel base); escalar exige señales de ≥ 2 jobs distintos; corregir Consequences |
| D2-6 | aud. | baja-media | D-233 se filtra por `queue_position` (`#n`), por `Q`/`rotate` (409 frente a rotar) y por `reprioritize_own` | ADR: para solicitantes `paused`, `Q`, `queue_position` y acciones sobre la disponibilidad **proyectada**: ninguna fila «Paused by you» lleva `#n` ni `reprioritize_own`, y rotar una `paused` da siempre lo mismo |
| D2-7 | aud. | baja | `HTTP Error NNN:` se busca en todo el stderr | ADR: también sólo en líneas `ERROR:` |
| D2-8 | aud. | baja | la racha cuenta usuarios «con cualquier solicitud» | ADR: sólo solicitantes `active`/`paused` en el momento del informe |
| D2-9 | rev. | baja | «excluye E» sin precisar; texto viejo (cabecera D-227 a D-235, párrafo R-M7, punto 3 de «Qué queda abierto»); sin prueba de D-237 | ADR: precisar (se salta el usuario entero en esa llamada); texto; añadir a I13 con un segundo usuario |
| D2-S | rev. + aud. | — | qué ve el pausado si el job compartido termina `failed`; el worker valida el nombre del evento de salud contra una tupla y no registra la lista de la racha; D-237 filtra por `user_id` del lote; nota de inanición `NOWAIT`; el informe retiene la fila global | **En la spec** |

## D3 · Re-cierre de la corrección D2 (`cfd6cf2`, 2026-10-21)

**Re-revisión: PASS.** D2-1, D2-3, D2-4 y D2-9 cerradas; lo nuevo (`melora_renew_lease`, el
disparador que suelta la lease, MLR03, `brake_signal_jobs`, I19, el salto del usuario entero y la
reserva admin sin cobro) no rompe el informe, el reaper, el progreso ni la reclamación. Las columnas de
`UPDATE` que conserva `melora_worker` cubren todo lo que el código escribe hoy.

| id | sev. | hallazgo | decisión |
|---|---|---|---|
| D3-B1 | baja-media | el ADR decía que un `REVOKE` de tabla no retira privilegios de columna; sí los retira | Corregido en el ADR: primero `REVOKE` de tabla, después `GRANT` por columna; la comprobación afirma también que las concedidas son escribibles |
| D3-B2 | baja | el reaper cierra el intento antes de tocar el job: si sus sentencias del job llevan el `EXISTS … ended_at IS NULL`, el job queda en `downloading` para siempre; las fixtures no pueden tocar intentos cerrados (MLR03) | **En la spec** (pieza del worker) |
| D3-B3 | baja | `melora_renew_lease` no valida el rango de `p_lease_ttl` | **En la spec** (pieza de las funciones) |

**Re-auditoría de la corrección D2: PASS.** D2-2, D2-6, D2-7 y D2-8 cerradas; D2-5 cerrada como se
pidió. Lo nuevo (`melora_renew_lease`, MLR03, reserva admin sin cobro) no abre nada.

| id | sev. | hallazgo | decisión |
|---|---|---|---|
| D3-A-R | media, aceptada | residual de D2-5: con un vídeo que siempre da 403, cada «Try again» cuesta hasta `max_attempts` frenos base de 5 min, sin límite en el tiempo; con k vídeos distintos escala hasta el nivel k | Aceptado en Consequences; **se mide en el paquete**; si se confirma, un job repetido que vuelve a dar señal pasa a `failed` sin backoff, o se limita «Try again» sobre jobs de `brake_signal_jobs` |
| D3-A1 | baja | la comprobación de permisos mira la lista de prohibidas: una columna futura no quedaría cubierta | **En la spec**: comprobar con lista permitida (toda columna escribible tiene que estar en la concedida) |
| D3-A2 | baja | `melora_app` conserva `UPDATE` de tabla entera sobre `acquisition_job`: un fallo de la API podría escribir `admin_priority` | **En la spec**: `REVOKE` por columnas de `admin_priority` para `melora_app` en 0035 hasta M24c |
| D3-A3 | baja | = D3-B3 (`p_lease_ttl` del latido) | **En la spec** |
| D3-A4 | baja | el texto dice que un worker comprometido sólo escribe en «su» intento; puede escribir en cualquier intento abierto (sigue siendo DoS fuera del modelo) | **En la spec** (corregir la frase al implementar) |
| D3-A-H | hipótesis | cancelar una fila «Paused by you» no debe responder distinto según el estado real; Downloads ordena por la proyección, no por el estado real; anclar la búsqueda a `^ERROR: \[youtube\] <id>:` | **En la spec** |
