# M25 · Copias de seguridad, restauración y recuperación — especificación

Estado: **borrador de planificación** (2026-11-19). Entrada: `m25-backup-inventory.md` (lo medido),
`docs/research/m25-backup-research.md` (el sector), ADR-0004 §6.1 y §8, ADR-0006 §13, ADR-0010 §3.3, ADR-0039 §6.
Decisiones del owner que fijan el alcance: **D-381** (M25 es el siguiente), **D-382** (las copias las gestiona
Melora), **D-383** (el llavero nunca viaja), **D-384** (se entrega de una vez, un solo paquete), **D-385** (una
restauración detectada invalida también las invitaciones pendientes).

## 0. Qué ya está decidido y no se vuelve a discutir aquí

| cosa | dónde |
|---|---|
| Qué entra y qué no entra en la copia: tres artefactos más manifiesto, con su lista de exclusiones | ADR-0004 §8.1 |
| El llavero **no viaja** con ningún artefacto; lo custodia el owner por otro canal | §6.1, **D-383** |
| El diario de seguridad vive en el volumen `instance`, que **ninguna restauración sobrescribe** | §8.2 |
| El checkpoint firmado vive en el volumen `keyring`, separado del diario a propósito | §8.2, D-90 |
| Señales de la compuerta S1-S5 y qué casos fallan cerrados | §8.3 |
| Secuencia de reconciliación, paso a paso, y su alcance tabla por tabla | §8.4, §8.5 |
| Tras restaurar se revocan **todas** las sesiones y se invalidan **todas** las invitaciones pendientes | D-89, **D-385** |
| La restauración histórica es una orden aparte, peligrosa, sólo por línea de órdenes | §8.6, D-93 |
| Las cuentas resucitadas por esa orden vuelven **desactivadas** | D-93 |
| Qué pasa si se pierde el diario o el llavero, caso por caso | §8.7 |

**Lo que esta especificación añade** es el reparto en piezas, las decisiones de implementación que el ADR de M25
tiene que cerrar, y las mediciones que faltan antes de escribir código.

## 1. Las ocho piezas, en orden

El owner recibe **un solo paquete de prueba al final** (D-384). El orden de abajo es el orden de los encargos, y
cada fila es **un encargo** (`.claude/rules/agent-boundaries.md`: una pieza por encargo; las pruebas de
integración son pieza aparte).

### P1 · La migración que endurece el espejo del diario

**Requisito previo, no opcional.** Aceptado con el APROBADO de M24a-1a (D-335, matiz 1); detalle en mejoras §48.1,
origen en `docs/quality/m24a-review-audit.md` (R-1, R-2, R-3). Hoy el espejo sólo está protegido por permisos de
columna y por 0057, donde el contador únicamente sube. Antes de que exista un lector que **actúe** sobre el diario:

- el contador `journal_generation` debe subir **exactamente +1**;
- un disparador `BEFORE INSERT` en `security_journal_entry` debe exigir `generation = journal_generation` y
  `journaled_at IS NULL`;
- el `UPDATE` debe permitir sólo el paso de `journaled_at` de NULL a un valor.

**Por qué va primera:** sin esto, quien tenga el SQL de `melora_app` puede forjar líneas que `flush` anexa con una
cadena de hashes válida, y el reconciliador las creería. Endurecer después de construir el lector es construir
sobre arena.

**Toca la base del owner.** Medición antes/después al estilo D-379, y la migración se aplica al reconstruir `api`
(el arranque migra solo, `api_entrypoint.py:220`).

### P2 · El artefacto de copia y su manifiesto

Cuatro cosas, y el manifiesto **se escribe el último y de forma atómica**, porque es la prueba de que la copia está
completa (§3, «qué es una copia buena»):

1. volcado lógico de **`melora` sola** — no del volumen, que se llevaría también `melora_ci`;
2. `/data/media` (el audio por sha256);
3. los originales persistentes de `artwork` (`**/original.*`, sin los `<perfil>.webp`; D-253);
4. exportación del diario de seguridad, **vaciado antes** para que la exportación incluya lo pendiente.

El manifiesto registra `instance_id`, la generación de borrado máxima contenida en el volcado, las `key_version` y
`digest_key_version` requeridas (§8.1) y —añadido aquí— **la revisión de Alembic del volcado**.

**Orden, tomado del sector:** Immich documenta hacer **la base primero y los ficheros después** cuando no se puede
parar el servidor; al revés, la base restaurada apunta a ficheros que la copia no tiene
(`m25-backup-research.md`). Melora copia en ese orden.

### P3 · La orden de restauración en el anfitrión y el marcador S1

`melora restore`, con `api` y `worker` **parados**. Escribe `/data/instance/restore-pending` (señal **S1**) como
primer paso, **antes** de tocar la base: es lo que hace detectable una restauración de un volcado sin borrados
posteriores (§8.3, «límite honesto de la detección»).

El prototipo **no dibuja ninguna restauración** (medido: la tarjeta de Almacenamiento sólo tiene copia nocturna,
última copia y «Back up now»), así que restaurar **no** tiene API ni pantalla. Es coherente con §8.6: la autoridad
sobre una restauración es de quien controla el anfitrión, el `.env` y el llavero.

### P4 · La compuerta S1-S5 y la reconciliación

El cuerpo del milestone, y lo que hoy **no existe**: `api_entrypoint.py:14` lo dice («los pasos 3-5 no existen
todavía: son M25»), y no hay ninguna tabla `restore_reconciliation`. Se implementa tal como está especificado en
§8.3-§8.5 y D-94, con la fase A de contención **por digest** antes de la fase B de purga, y con las sesiones y las
invitaciones revocadas en la fase A (D-89, D-385).

**Va después de las migraciones y antes del bootstrap del Owner**, que es donde el orden actual deja el hueco:
hoy la secuencia es migraciones → relleno de digests → arranque del diario → bootstrap.

### P5 · Validación del checkpoint firmado al arrancar

`checkpoint.py` lo dice de sí mismo: «aquí sólo se ESCRIBE; su validación completa al arrancar es de M25». Es lo
único que detecta el **truncamiento de la cola** del diario, que la cadena de hashes por sí sola no ve (D-90). Si
la cola no coincide con el checkpoint ⇒ fallo cerrado.

### P6 · Los dos restos de estado de seguridad

- **`credential_state` / `CREDENTIAL_RESET_REQUIRED`** (D-104, D-105): su escritor es la reconciliación, y
  ADR-0039 §306 dice que M25 lo añade al canje. Hoy el break-glass avisa de ello como consejo y no finge otra cosa
  (`owner_break_glass.py:84`, y la prueba de integración lo fija).
- **El tipo `external_account_unlinked`**: la migración 0056 lo excluyó a propósito — «lo añade M25 con su lector,
  en una migración propia que ampliará el CHECK». Reaplicarlo es *fail safe*: se vuelve a eliminar la credencial
  restaurada y el usuario vuelve a enlazar (ADR-0012).

### P7 · Copia nocturna, retención y API de administración

Lo que D-382 desbloquea. Tres decisiones que estaban aparcadas **esperando precisamente esto** y que ahora sí se
pueden cerrar, porque Melora ya sabe cuál es su copia más antigua:

1. **¿Puede caducar o compactarse el diario?** §8.2 dice que en v1 no, *porque* con copias delegadas Melora no
   sabía cuál era la copia más antigua. Con copias gestionadas, sí lo sabe. **Regla propuesta:** un registro se
   puede compactar sólo si **toda** copia restaurable es posterior a él. A ~300 bytes por registro no hay prisa,
   así que la recomendación es **dejarlo sin caducidad en M25** y anotar la regla; es la opción que no puede
   perder una garantía por un ahorro que no hace falta.
2. **¿Quién pone el marcador S1?** Con copias gestionadas, **lo pone `melora restore`** (P3). El operador a mano
   sigue siendo el camino válido para una restauración hecha por fuera.
3. **¿Qué es una copia buena, y qué pasa cuando una noche falla?** Ver §3.

### P8 · La pantalla de Almacenamiento

Del prototipo móvil (L1318-1327), hoy oculta en el cliente: interruptor «Nightly backup — At 03:00, external
disk», fila «Last backup — today 03:00» y acción «Back up now». Más el segmento «Copias» de la barra de disco
(B06 del inventario de M24b, que dependía de M25). El escritorio **no dibuja copias**, así que no se inventa.

Aplica `.claude/rules/ui-feedback.md`: «Back up now» responde en ≤ 100 ms, una copia en curso **no se puede
parecer a una pausa ni a un fallo**, y un fallo deja marca persistente.

## 2. Lo que el ADR de M25 tiene que decidir

`.claude/rules/architecture.md` exige ADR antes de tocar el backend, porque esto introduce un modelo operativo y
de despliegue. Las decisiones, con lo medido delante:

| decisión | lo medido | opciones |
|---|---|---|
| **Quién ejecuta `pg_dump` y con qué rol** | no está en la imagen de `api`; sí en el servicio `postgres` (16.15, igual que el servidor). `melora_app` tiene permisos por columna (§7.1) | (a) añadir el cliente 16 a la imagen de `api`; (b) ejecutarlo en el servicio de base de datos; (c) un servicio de copia propio. Hace falta decidir también **con qué rol**: un volcado completo no lo puede hacer un rol con permisos por columna |
| **Dónde cae la copia** | no hay ningún montaje de destino en el compose | montaje nuevo en los dos ficheros de compose. El volcado lleva todo el `UserPrivateState` **en claro**: el destino es una decisión de seguridad |
| **Copiar `/data/media` desde dónde** | `api` monta `media` en **sólo lectura**; el worker con escritura | quien copie necesita lectura; quien **restaure** necesita escritura, y por eso restaurar va con los servicios parados |
| **Atomicidad del manifiesto** | — | el manifiesto se escribe el último, con `fsync` y renombrado atómico. Una copia sin manifiesto **no es una copia** |
| **Volcado más nuevo que la imagen** | el arranque migra sólo **hacia delante** | se registra la revisión de Alembic en el manifiesto y la restauración **se niega** si el volcado es más nuevo que el código |
| **Compactación del diario** | ~300 bytes por registro; 28 KB hoy | la regla de P7.1; recomendación: no caducar en M25 |
| **Validación de un diario importado** | el checkpoint vive en `keyring`, que **no viaja** (D-383) | hay que decir con qué se valida una exportación aportada por el operador cuando su checkpoint no está |

**Registros obligatorios que no se pueden olvidar:** una clave de advisory lock nueva va a
`docs/specifications/advisory-lock-keys.md`; un permiso nuevo y un evento de auditoría nuevo pasan por los
guardianes de enums (mejoras §59); una tabla nueva que referencie `app_user` **tiene que entrar en el `TRUNCATE`
de `tests/integration/test_owner_bootstrap.py`**, que falla a propósito si falta (`.claude/rules/server.md`).

## 3. Qué es una copia buena, y qué pasa cuando una noche falla

Propuesta, para cerrar en el ADR:

- **Una copia es buena si y sólo si tiene manifiesto.** Es la única definición que no depende de mirar dentro.
- **Una copia que falla a mitad no sustituye a la anterior**: se escribe aparte y se descarta, y la última buena
  sigue siendo la última buena. La fila «Última copia» muestra **la última buena**, no el último intento.
- **Un fallo deja marca persistente** en Administración, no un aviso que se va (regla 3 de `ui-feedback.md`).
- **Melora no promete haber probado que la copia restaura.** El sector tampoco lo hace: de Jellyfin, Navidrome e
  Immich, **ninguno documenta probar la restauración**, e Immich es el único que verifica la restauración sola
  (punto de retorno antes de empezar y marcha atrás automática si falla). Si Melora quiere afirmar «copia
  verificada», tiene que decir **qué** verificó: hoy, como mucho, que el manifiesto cuadra con lo copiado.

## 4. Lo que hay que medir antes de implementar

Las tres del inventario §4, más una que apareció hoy. **Todas en `melora_ci` o en una base de usar y tirar, nunca
en `melora`**, con `SELECT current_database()` comprobado antes de escribir, y el volcado de una base real fuera
del árbol y borrado después:

1. Si el diario tolera un checkpoint más antiguo o más nuevo que la cola, y qué hace al arrancar.
2. Que un volcado con `alembic_version` antiguo **llega a `head`** sin intervención. El orden del arranque ya lo
   hace plausible (migraciones primero), pero hay que verlo.
3. Cuánto tarda de verdad un volcado y una restauración con ~213 MB de base y ~972 MB de ficheros.
4. **Que hoy restaurar deja el servidor sin arrancar**, que es la línea base contra la que se mide P4. Medido por
   lectura de código (`verify_journal_against_mirror`); falta verlo ocurrir.

## 5. Riesgos que asumo por escrito

- **D-384 quita los puntos de control intermedios.** Ocho piezas sin aprobación del owner entre ellas: la
  verificación entre piezas es entera mía, y el re-cierre de `.claude/rules/milestone-gates.md` se aplica al diff
  acumulado antes del paquete.
- **P4 es la pieza más grande del proyecto hasta ahora** y toca seguridad. No cabe en un encargo: se parte dentro
  (compuerta, fase A, fase B, verificación y cierre), y sus pruebas de integración son encargos aparte.
- **La prueba de verdad es un viaje de ida y vuelta**, y exige parar los servicios del owner. Hay que planificarlo
  con él, no sorprenderle.
- **Un volcado de su base es material sensible.** No entra en el árbol, no entra en el scratchpad más tiempo del
  necesario, y se borra.

## 6. Qué no entra en M25

- Copias a un destino remoto o a la nube: no está decidido y nada lo pide.
- Cifrado del artefacto de copia: §6.1 ya decide que los secretos van cifrados **dentro** del volcado y que el
  llavero no viaja; cifrar el artefacto entero es otra decisión y no está tomada.
- El desglose completo de la barra de disco más allá del segmento «Copias» (B06 sigue con lo acordado en M24b).
