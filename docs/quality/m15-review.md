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
