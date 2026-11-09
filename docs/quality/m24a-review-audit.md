# M24a · Revisiones y auditorías

## Auditoría de diseño de ADR-0039 (`5418cc9c`): FAIL, 2026-11-06

Auditoría de sólo lectura, hecha por security-auditor. Con A1-A4 corregidos en el ADR, el veredicto pasa a PASS.

### Bloqueantes

| # | Sev. | Hallazgo | Remedio |
|---|---|---|---|
| A1 | alta | El `search_path = pg_catalog, public` de `delete_user_account` reabre I1. `melora_app` hereda `TEMPORARY` de `PUBLIC`, así que puede sombrear `app_user` con una tabla temporal y dejar seudonimizado a un usuario vivo. Contradice la norma de `0008:69-71` | `search_path = pg_catalog, pg_temp`, con todos los objetos calificados con `public.`. Opcional: `REVOKE TEMPORARY … FROM PUBLIC`. Añadir la variante con tabla temporal sombra al ataque I1 de `scripts/attack_audit_triggers.py`, y verla en rojo |
| A2 | media | La entrada `users.delete` se comprueba «en la transacción» comparando `transaction_timestamp()`, que es una heurística | Comprobar `xmin = pg_current_xact_id()`, la acción, el objetivo y que el actor no sea `system`. Probarlo también con savepoints |
| A3 | media | Un token de reset emitido con un rol se canjea con otro, lo que rompe D-24. Tres casos: un Listener ascendido después, el Owner que ya traspasó la propiedad y un objetivo desactivado | Al canjear, bajo `FOR UPDATE`: volver a evaluar `canActOn` con el estado actual, exigir que emisor y objetivo sigan activos y que el objetivo no sea Owner. Cambiar el rol, desactivar o traspasar revoca los resets pendientes del afectado y los que él emitió |
| A4 | media | Las invitaciones de un emisor desactivado o degradado siguen valiendo | `register` exige que el emisor esté activo y que su rol actual cubra el rol ofrecido. O bien desactivar o cambiar el rol revoca sus invitaciones pendientes |

### No bloqueantes

| # | Sev. | Hallazgo | Remedio |
|---|---|---|---|
| B1 | media | El 503 por fallo del diario también bloquea las operaciones que contienen un ataque | Las restrictivas (desactivar, revocar, retirar, degradar, cambiar credencial) siguen adelante con `journaled_at = NULL` y una alarma. Las expansivas devuelven 503 |
| B2 | media | Con varios `api`, el fichero del diario puede quedar fuera de orden | El escritor, con el bloqueo del fichero, vacía todas las filas pendientes en orden de `generation`. Probarlo con dos escritores |
| B3 | baja-media | Faltan las reglas sobre uno mismo, y un cambio de rol puede dejar la instancia sin Owner | En `canActOn`, nadie es objetivo de sí mismo. El Owner sólo cambia por `owner.transfer`. Las concesiones son un conjunto cerrado, y un Admin sólo da las que tiene. Pruebas negativas |
| B4 | baja | `/events` sigue abierto hasta 30 s tras desactivar o revocar | El servidor cierra el stream de esa sesión ante `status_changed` y `session.revoked` |
| B5 | baja | El razonamiento de `client_base_url` es erróneo, aunque la conclusión se sostiene | Validación estricta: sólo `http`/`https`, sin userinfo, ruta, consulta ni fragmento, y host acotado. `http` sólo para IP privadas o `localhost`, comprobado por sintaxis y sin DNS. Guardar la base usada |
| B6 | baja | Las páginas `/invite` y `/reset` repiten el código sin validarlo | Validar alfabeto y longitud, o mostrar la página genérica. Añadir `nosniff` y `frame-ancestors 'none'`. El GET no debe tener efectos, con prueba. Redactar la ruta en todos los registros, incluidas sus variantes |
| B7 | baja | El canje del reset no tiene límite de tasa | Un límite como el de `register`. Limpiar `CREDENTIAL_RESET_REQUIRED`, revocar los refresh y purgar las filas terminales |
| B8 | baja | Procesado de avatares. Confirmado que la ruta de carátulas no puede servir `avatars/` (`media_artwork.py:154`, `artwork_files.py:47-62`) | No usar el directorio temporal de carátulas. Validar `file_key`. Comprobar píxeles antes de `load()` y usar el semáforo `image_cpu`. Un solo fotograma, `exif_transpose`, `nosniff`/`private`, y el 404 igual que el 403 |

### Hipótesis

H1 (media si se confirma): la función confía en el `subject_digest` que recibe, así que permite plantar el tombstone de un usuario vivo o mezclarlo con otro.

Remedio:

- guardar el digest en `app_user` al crear el usuario, de forma inmutable;
- que la función use ese digest y no el parámetro;
- fallar si el tombstone ya existe.

### Riesgos aceptados por el owner, con la severidad afinada

- **El código va en la ruta.** No es simétrico: el reset da la toma de una cuenta existente, hasta Admin, durante 24 h. La alternativa con fragmento (`#CODE`) la decide el owner.
- **Detrás del túnel sin M26, el límite por IP se vuelve global.** El riesgo es una denegación de servicio, no fuerza bruta. Mitigación: no descontar los intentos con código válido.
- **Un Admin puede tomar la cuenta de un Listener mediante un reset.** Es inherente a `users.manage` y queda auditado.

## Re-auditoría de diseño de ADR-0039 (`5431f5ee`): PASS, 2026-11-06

A1-A4 y H1 quedan cerrados, cada uno con su escenario comprobado. B1-B8 quedan incorporados. El `reason` de
`/invitations/preview` no es un oráculo: hace falta un código real. El relleno del digest al arrancar no deja ninguna
ventana explotable.

| # | Sev. | Hallazgo | Remedio |
|---|---|---|---|
| N1 | baja | La exclusión del actor `system` depende de que `session_user = melora_app` | Invertirla: sólo se admite `system` si `session_user` es el rol de consola |
| N2 | media-baja | Con un código válido no hay límite de intentos. Permite enumerar usuarios en `register` y gastar CPU con Argon2 | Eximir del límite sólo los códigos canjeables ahora, comprobar el código antes de Argon2 y poner un tope de fallos por código |
| N3 | baja | El disparador de inmutabilidad del digest es incompleto | Prohibir valor→NULL y cambiar la versión, comprobar el tombstone también en NULL→valor, exigir digest en todo INSERT nuevo y hacer idempotente el relleno |
| N4 | baja | `preview` no revalida al emisor como hace A4 | Que lo revalide y devuelva `valid:false` |
| N5 | baja | El canje del reset no exige que el emisor conserve `users.manage`, y falta el orden de bloqueo del contador del diario | Exigirlo. Bloquear `app_user` primero y el contador el último, con Argon2 fuera |

La enmienda a ADR-0004 refuerza.

## M24a-1a · Auditoría de código (`351e8ed8..ab2d6d89`): PASS, 2026-11-06

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| M1 | media | El break-glass lanza `JournalFormatError` sin capturar si el Owner aún no tiene digest. Pasa cuando 0055 se aplicó pero el arranque se detuvo antes del relleno, por ejemplo por un llavero ausente. Es justo el caso en que hace falta el break-glass | **Arreglar:** el break-glass carga el llavero verificado y rellena el digest del Owner (`NULL→valor`) antes de `stage`. Sin llavero, el error debe ser claro. Prueba con el Owner sin digest |
| B1 | baja | El límite de intentos de `/me/password` es un contador propio de 5/min, distinto del de login y reauth, y en memoria. Los fallos sólo van al log | **Aceptado.** Se corrige el texto de ADR §5. Auditar los fallos queda para mejoras |
| B2 | baja | `flush` se fía de la generación de la última línea del fichero. Una línea falsa haría marcar como anexadas filas que no se escribieron | **Arreglar:** en `flush`, comparar el `instance_id` de la cola con el del espejo y rechazar si su generación supera la del espejo |
| B3 | baja | 0056 concede de más: `INSERT` en `security_journal_state`, y `UPDATE` del contador sin impedir que baje | **Arreglar en 0056**, que aún no se ha aplicado a `melora`: quitar el `INSERT` y añadir que el contador sólo pueda subir |
| B4 | baja | El checkpoint no guarda la versión de la clave de su MAC | **Arreglar ya**, antes de que el formato se congele: `key_version` dentro de lo firmado |

## M24a-1a · Revisión de código (`351e8ed8..ab2d6d89`): PASS con hallazgos, 2026-11-06

El formato `v:1` no necesita ningún cambio.

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| H1 | media | Con la base restaurada desde una copia anterior (espejo en 5, fichero en 10), S4 deja arrancar y `flush` marca como anexadas filas que nunca se escribieron. Se pierden eventos en silencio | **Pieza F1a**, junto con B2 de la auditoría: S4 se niega si la cola del fichero va por delante del espejo, y `flush` comprueba el `instance_id` y la generación |
| H2 | media | La lectura de la cola al arrancar y el checkpoint no toman el `flock`. Una línea a medias rechaza el arranque sin motivo, y el checkpoint puede retroceder | **Pieza F2** |
| H3 | media | El break-glass falla si el Owner no tiene digest (lo mismo que M1 de la auditoría) | **Pieza F3** |
| H4 | media | El break-glass puede quedarse la generación 1 antes que `journal_initialized`, y el diario se quedaría sin línea inicial para siempre | **Pieza F1b:** `stage` inserta `journal_initialized` si el contador está a 0 |
| H5 | media | El 429 cuenta todos los intentos, también los 400 y los 204 | **Aceptado** como decisión explícita: es más simple y no da ventaja a un atacante. Se corrige el docstring en F1b |
| L1 | baja | No se comprueba el retorno de `os.write`. Una escritura parcial deja una cola corrupta y la instancia no vuelve a arrancar | **F1b:** repetir la escritura hasta completarla o lanzar antes de marcar. La recuperación de una cola truncada se documenta en la spec |
| L2 | baja | La desviación de S4 (tolerar el fichero ausente si nunca se anexó nada) contradice el texto de la spec | **Aceptada.** Se escribe en la spec §1.3 y §1.7 |
| L3 | baja | La canonicalización depende de `json` de Python y de lo que devuelva `jsonb` (floats, enteros grandes, `\u0000`) | **Pieza F5:** el payload sólo admite str, int y bool, y se documenta Python `json` como la referencia |
| L4 | baja | `preflight` crea el fichero con `O_CREAT`, también desde la sonda de salud | **F1b:** comprobar sin crear |
| L5 | baja | Si se cancela una espera de `flock` dentro de `to_thread`, el hilo queda bloqueado | **F2:** espera con límite |
| L6 | baja | Una sesión revocada a mitad devuelve 403 `auth.invalid_current_password` | Aceptado: la siguiente petición da el 401 |
| L7 | baja | El break-glass crea el fichero con 0600 y quizá con otro usuario del contenedor | **F3:** comprobar el usuario del contenedor y documentar que el break-glass corre en `api` |
| L8 | baja | El cliente muestra en una interfaz en inglés el `detail` de la política, que el servidor manda en español | **Pieza F7 (cliente):** texto propio en `AppStrings` |

### Re-auditoría de los arreglos F1a-F5 y F7 (`c8c4cb26..fe423ebb`): PASS, 2026-11-06

M1, B2 y B4 quedan cerrados. Lo nuevo:

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| L-A | baja | `write_checkpoint` se niega a reemplazar un checkpoint «mayor» sin comprobar su MAC. Uno falso con generación enorme lo congela en silencio | **F6:** validar la MAC antes de compararla (si no es válida, se reemplaza) y registrar un aviso al saltar la escritura |
| L-B | baja | `_VERSIONS_IN_USE_SQL` no incluye `app_user.digest_key_version`. Con el llavero perdido, el break-glass o `api` generarían una clave nueva y errónea, y el operador vería «No se ha hecho nada» | **F6:** añadir esa columna, para que perder el llavero con digests ya guardados sea `KeyringUnavailableError` |
| I-1 | info | El break-glass sólo captura `ConfigurationError`. Un error de la base sale como traza | **F6:** capturar también `SQLAlchemyError` y `OSError` e imprimir sólo el tipo |

### Re-revisión de los arreglos F1a-F5 y F7 (`c8c4cb26..fe423ebb`): PASS, 2026-11-06

H1, B2, H4, L1, L4, H5, H2, L5, M1, H3, L7, L3, B4 y L8 quedan cerrados. No hay interbloqueo entre la base y el fichero.

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| N1 | baja-media | El checkpoint, en el volumen `keyring`, no lleva `instance_id`. Si se restauran la base y la instancia desde una copia más antigua, se congela en silencio | **F6a**, junto con L-A: firmar el `instance_id` en el checkpoint, validar la MAC antes de negarse a reemplazarlo y registrar un aviso al saltar la escritura |
| N2 | baja | Los vaciados de `/me/password` y del break-glass no escriben el checkpoint, y el vaciado periódico no lo hace si no anexa nada | **F6a:** el vaciado periódico escribe el checkpoint si la cola va por delante de él, y `/me/password` usa `flush_and_checkpoint` |
| N3 | info | Si se cancela la espera en Windows, el hilo sigue sondeando hasta 10 s sobre un descriptor ya cerrado | **F6b:** bandera `cancelled` o un docstring exacto |
| N4 | baja | No hay prueba de que `on_appended` corra con el bloqueo puesto, y en el cliente queda `ChangePasswordPolicyViolation.message` sin usar | **F6a**: la prueba. El dato sin usar del cliente va a mejoras |

Orden: F6a (checkpoint: L-A, N1, N2, N4) → F6b (llavero y break-glass: L-B, I-1, N3) → F4 (0056, B3) cuando termine la batería.

### Re-revisión de F6a, F6b y F4 (`d11cc194..123cf481`): PASS, 2026-11-06

L-A, N1, N2, N4, L-B, I-1, N3 y B3 (lo pedido) quedan cerrados, sin regresiones. Lo que queda es bajo o informativo y va a mejoras §48:

- N3 queda estrechado, pero en Windows de desarrollo sigue habiendo una ventana de microsegundos;
- `checkpoint_ahead` se repite cada 60 s;
- falta la prueba que fija `flush_and_checkpoint` en `/me/password`;
- detalles de estilo.

### Re-auditoría de F6a, F6b y F4 (`d11cc194..123cf481`): FAIL bajo, 2026-11-06

L-A, N1, L-B e I-1 quedan cerrados. B3 no queda cerrado del todo:

| # | Sev. | Hallazgo |
|---|---|---|
| R-1 | baja | El disparador de 0057 deja subir el contador hasta el máximo de `bigint`. El siguiente `stage` falla siempre (DoS), o un salto deja el fichero parado en un hueco |
| R-2 | baja | El `INSERT` en `security_journal_entry` permite preinsertar `generation+1`. Así se consigue un DoS por choque de clave primaria y una línea forjada que `flush` anexa con la cadena válida |
| R-3 | baja | El `UPDATE (journaled_at)` sin guarda permite marcar como anexadas filas que no se escribieron, o devolverlas a NULL |

**Decisión del orquestador: aplazado a M25 como requisito previo, sin arreglo en M24a-1a.**

- Los tres exigen el SQL del rol `melora_app`. Con él, ese atacante ya puede borrar usuarios, revocar todas las sesiones o desactivar cuentas, porque tiene `DELETE` y `UPDATE` sobre `app_user`. Proteger el contador frente a ese rol no es una frontera de denegación de servicio que tenga sentido.
- El riesgo que importa es R-2, la línea forjada. Sólo es grave cuando algo **actúa** sobre el diario, y eso es la reconciliación tras restaurar de M25, que todavía no existe.
- **Requisito de M25, anotado también en ADR-0039 §6 y en mejoras §48:** antes de que exista el lector de reconciliación, una migración tiene que:
  - exigir `+1` exacto en el contador;
  - añadir un disparador `BEFORE INSERT` en `security_journal_entry` que exija `generation = journal_generation` y `journaled_at IS NULL`;
  - permitir en `UPDATE` sólo el paso de `journaled_at` de NULL a un valor.

  Además, el lector tiene que tratar el diario como no fiable mientras no se valide contra el checkpoint.

Las piezas de servidor van en secuencia: F1a, F1b, F2, F3 y F5. F4 (0056, B3) espera a que termine la batería, porque cambia una migración. F7, del cliente, va en paralelo. Las de ADR-0006 son neutras, salvo B3 y B4. La de ADR-0011 §6 debilita y está aceptada.

## M24a-1a · Batería e integración I1-I3 (2026-11-07)

**Batería** de integración sobre `123cf481` y posteriores: 2475 pasan, 3 fallan y 1 se omite (la de siempre). Las 2121 omitidas
de más eran `tests/concurrency`, que sólo corre con `-m concurrency`; las metí en la orden por error. Los 3 fallos estaban en
`test_keyring_at_startup.py`, y eran de la prueba: tras L-B, los digests de `app_user` cuentan como estado guardado, y la
`melora_ci` compartida ya no parecía un primer arranque. Arreglado en `9458330d`, con una prueba nueva del rechazo L-B que se
vio en rojo.

**Integración**, cada pieza con su mutación vista en rojo y revertida:
- `b9d586cd` (**I1**): el disparador de 0055, ME001 a ME004 y rellenos concurrentes.
- `ee9915d6` (**I2**): el diario. B2 cubre la transacción abierta y el hueco; S4 cubre el fichero ausente y el de otra
  instancia.
- `3b2c8baf` (**I3**): `/me/password` de extremo a extremo y B1.
- `828d31fb` (**I3b**): el break-glass escribe en el diario como `melora_owner` y rellena el digest.

La igualdad entre el digest al crear y el de la lápida está cubierta por construcción, porque las dos rutas llaman a
`compute_subject_digest`.

### Auditoría de `63a30f16..828d31fb`: PASS
Sólo pruebas, sin hallazgos. Las URL salen de `test_db_env` y se niegan a apuntar a `melora`. El diario, el checkpoint y la
clave van a `tmp_path`. `DISABLE TRIGGER` va en la misma transacción que `ENABLE`. No hay secretos reales.

### Revisión de `63a30f16..828d31fb`: FAIL medio, cerrado
1. **Medio.** La N5 escribía su propio orden de bloqueo y no probaba el producto. Rehecha en
   `test_security_journal_lock_order.py` (`0cabd1aa`):
   - dos `/me/password` de usuarios distintos;
   - el break-glass contra el `/me/password` del propio Owner, con el entrelazado forzado.

   La mutación de poner `stage` antes del `FOR UPDATE` del usuario da rojo, un 503 por error de base. Que sea un 40P01 se
   infiere del montaje: el SQLSTATE no se capturó. El break-glass no se mutó por su lado.
2. **Medio.** En B2, una transacción podía quedar abierta y colgar el `TRUNCATE` del desmontaje. Cerrado en `b04b5d21`: un
   fallo forzado termina en 18 s.
3. **Bajo.** H4 (contador a 0) sólo se recorre con la base nueva. Anotado en `b04b5d21`; lo cubren las pruebas unitarias del
   escritor.

**Re-revisión de `828d31fb..0cabd1aa`: PASS.** Los tres quedan cerrados. Hallazgo nuevo, bajo: la sonda de `pg_locks` miraba
todo el clúster. En `769854a0` ahora exige que el bloqueador sea el pid del break-glass (`pg_blocking_pids`). Re-revisión de `769854a0`: PASS.

### Rebuild y emulador (2026-11-07)
Hay que retirar la nota sobre `flock`: el rebuild aplicó 0055-0057 a `melora`, rellenó el digest de las 2 cuentas, inicializó
el diario y escribió el checkpoint. Es la **primera ejecución real del `flock` POSIX**, y funciona.

En el emulador, con el oyente desechable `m24a-prueba`:
- con una contraseña actual errónea sale «Wrong password.» y no cambia nada;
- con la correcta, devuelve 204 y la otra sesión queda revocada con `password_changed`. La actual sigue viva y con
  `reauth_at`. Se escriben la auditoría y la línea `credential_changed`. La contraseña antigua da 401 y la nueva, 200.

**Defecto encontrado:** la lista de sesiones no se refrescaba en el sitio (ui-feedback, regla 2). Se arregló en
`07dbf863`: la revisión dio PASS (hallazgo bajo anterior en mejoras §48.8) y la auditoría también. Comprobado de nuevo en
el emulador: al guardar, la lista se queda sólo con la actual.

**Laguna que sigue (superada, ver arriba):** el `flock` POSIX no se ha ejecutado nunca. Las pruebas corren en Windows (`msvcrt.locking`), y su
primera vez real será el rebuild.

## M24a-1b · Revisión y auditoría (2026-11-07)

### Auditoría anticipada de S3 (`f64590b6`): BLOQUEADA medio, cerrada en `bd604d8b`
- **F1:** `crop` sobre la imagen entera disparaba el tope global de 4 MP de Pillow después de un `load()` completo.
  Con eso, una PNG pequeña costaba 160–320 MB, y además rechazaba PNG reales de más de 2000 px. Arreglo: `resize(box=)`
  y la orientación aplicada a la imagen de 512.
- **F2:** el `draft` no reducía los JPEG de proporción extrema. Topes desde la cabecera, decididos por el orquestador:
  PNG 16 MP, JPEG 24 MP, proporción 4:1 y lado de 12000 px.
- **F3:** mapeo defensivo de `struct.error`, `IndexError` y `KeyError`. En Pillow 13 no se reproduce.
- **F4:** el ICC del PNG llegaba a la salida. Arreglo: `icc_profile=None` y `info` limpio.

### Servidor `6ea4926d..bd604d8b`
**Revisión: PASS.**
- M1: un error después del COMMIT borraba el fichero nuevo.
- M2: un `OSError` abortaba el barrido.
- Bajos: L1 (el nombre de una prueba), L2 (`_SessionGone` respondía 403), L3 (el 409 se detectaba por el texto del
  error) y L4 (ZWJ prohibido).
- Decisión del orquestador sobre L4: se admite ZWJ, porque Spotify admite emojis compuestos.

**Auditoría: PASS.**
- C1: copia premultiplicada en `resize` de RGBA, unos 130 MiB por hueco de CPU.
- H1: los JPEG progresivos guardan coeficientes a resolución completa.
- H2: los sustitutos sueltos no se filtraban (`Cs`) y llegaban a `asyncpg`, que daba un 500.
- Info:
  - el avatar de un usuario desactivado se sigue sirviendo (se decide en M24a-2);
  - `PATCH /me/profile` no tiene límite de peticiones;
  - `PUT /me/avatar` no tiene límite por usuario;
  - `api` no tiene `mem_limit`.

**Arreglos en curso, uno por encargo:**
- **A:** decodificador (C1, H1).
- **B:** avatar (M1, M2, L1 y límite por usuario).
- **C:** email y perfil (L2, L3, L4, H2 y límite de peticiones del perfil).

### Cliente `6ea4926d..73cef3ab`
**Auditoría: PASS.**
- Los bytes del avatar no se liberan al cerrar sesión.
- La imagen se decodifica sin `cacheWidth`.
- `image_picker` deja una copia con EXIF y lee el fichero antes de comprobar su tamaño.

**Revisión: FAIL medio.**
- M1: cerrar la hoja mientras se guarda deja el cliente desactualizado sin avisar.
- M2: el spinner de Save ignora `reduceMotion`.
- Bajos:
  - L1: un fallo del avatar queda cacheado.
  - L3: los nuevos setters no tienen guarda de época.
  - L4: la prueba de «sin salida» es vacua.
  - L5: los botones no tienen semántica.
  - L6: un mensaje es engañoso en el fallo parcial.
- Desviaciones 1:1 que decide el owner:
  - la pista de «email vacío»;
  - `StatusBanner` en lugar de `.persist`;
  - falta el host en el subtítulo de D09;
  - el «Change» azul;
  - el sitio de la lista de sesiones.

### Cierre de M24a-1b (2026-11-07)
**Arreglos** (cada uno con su mutación vista en rojo):
- **Servidor** (`4a048d75`, `86e77028`, `230ba9ea`, `8512db29`, `02f771de`):
  - decodificador por franjas;
  - JPEG progresivo y no entrelazado con tope de 8 MP;
  - el commit ambiguo no borra el fichero;
  - el barrido sigue aunque falle un fichero;
  - límites por cuenta;
  - el 409 se detecta por sqlstate;
  - ZWJ sólo dentro de emojis, y Cs, Co y Cn prohibidos;
  - un sustituto suelto en la contraseña da 400;
  - la auditoría guarda el nombre anterior al cambio.
- **Cliente** (`d9335b78`, `962dbf36`, `98a365a0`, `aa01f67f`, `3d9be263`, `b82c4978`):
  - cerrar mientras se guarda;
  - `reduceMotion` y semántica de botón;
  - caché del avatar, selector y guardas por usuario;
  - host y «Change» azul (D09);
  - vista previa sin aplastar y caché real de Android;
  - la página «Edit profile» de M0, que pasa a ser real.

**Últimas pasadas:** re-revisión y re-auditoría de E y 5: PASS. Revisión de las pruebas I1 y del arreglo 6: PASS. Los
restos bajos están en mejoras §48b.

**Integración** (`394cd4ae`, `c26890a3`, `0521a143`):
- email y perfil: 12 pruebas;
- avatar de extremo a extremo con la app completa: 16 pruebas.

**Rebuild:** 0058 y 0059 aplicadas a `melora`. Imágenes de respaldo `:pre-m24a1b`.

**Emulador** (con `m24a-prueba`): se cumplen los 5 criterios de §2.5. Se comprobó en la base: email NULL, foto
512×512 que se borra al quitarla (fila y fichero) y auditoría sin valores. El emulador encontró la página «Edit
profile» de M0 sin conectar; se arregló (arreglo 6) y se volvió a comprobar.

**Arreglos en curso, uno por encargo:**
- **1:** M1.
- **2:** M2, L5 y L6.
- **3:** caché del avatar, L1, L3 y las notas de la auditoría.
- **4:** L4 y los huecos 1:1 (host y «Change» azul).

## M24a-2 · Revisión, auditoría, integración y emulador (2026-11-07)

**Servidor S1-S7 y cliente C1-C4.**
- Revisión y auditoría del servidor: PASS con hallazgos.
  - Un medio: un actor desactivado a mitad de la petición podía seguir actuando.
  - Bajos: una segunda conexión del pool con los bloqueos tomados; un motivo de revocación desconocido deshacía la
    revocación; 0060 permitía escribir `granted=true`; no había un código propio para la cuenta desactivada.
  - Se cerraron con los arreglos A `ef677901`, B `28da98d4` (migración 0061) y C `9d933881`.
  - La re-auditoría de A-C dio PASS.
- Revisión y auditoría del cliente: PASS con hallazgos, cerrados en P1 `502ab3ae` y P2 `eba407dc`:
  - orden por `permissions_version` dentro de cada época;
  - mensaje pendiente por llamada;
  - `select` del servidor, ventana de 7 días fija, rutas codificadas y la puerta de `users.read`.

**Integración.**
- I1 (`9e259a35`): 14 pruebas contra la base real. Encontró que el id de revisión de 0061 no cabía en VARCHAR(32);
  se renombró en `cc09e255`, con una prueba de arquitectura que lo vigila.
- I2 (`a39c5230`): cierre del stream entre 47 y 200 ms con dos procesos api. Encontró que `/events` exigía
  `downloads.request` y que quitar las descargas mataba todo el tiempo real; arreglo D `f577772a`.
- Batería completa: 2549 verdes y 1 roja. La roja era una aserción de M24a-1b sin `avatar_version`, arreglada en
  `bc197fbb`.

**Último tramo `9d933881..HEAD`:** re-revisión PASS y re-auditoría PASS, con hallazgos que se cerraron:
- P3 `4b5caa98`: el bootstrap inicial siembra `permissions_version`, sólo si la época no cambió durante la espera.
- `552a8540`: pruebas de que el filtro de descargas descarta `downloads.changed` y `download.progress`, y del 503.
- L1 `7f9f85fa`: `admit` antes de leer permisos, así una revocación durante la lectura cierra el stream; el resumen
  vacío sale de `DownloadRowState`.

**Re-revisión y re-auditoría de `eba407dc..7f9f85fa`:**
- Revisión: PASS.
- Auditoría: **FAIL medio (M1)**. La revalidación de 30 s seguía exigiendo `downloads.request` y cerraba en bucle el
  stream de quien no lo tiene.
- Se arregló en `f2bc60ed`: `is_alive` compara el permiso actual con el de la admisión, lo que también cubre los
  avisos perdidos (H1).
- Integración en `7a030a51` y prueba de la ruta en `1d556458`.
- Revisión y auditoría de `7f9f85fa..HEAD`: PASS las dos. Los restos bajos están en mejoras §48c, puntos 4, 5 y 9.

**Rebuild.** 0060 y 0061 aplicadas a `melora`, con permiso del owner. Imágenes de respaldo `:pre-m24a2`.
- La primera construcción horneó la mutación temporal de un agente (`can_see_downloads=True`).
- Se detectó leyendo el fichero dentro de la imagen y se reconstruyó con el árbol limpio antes del `up`.

**Emulador** (Pixel_10_Pro). La interfaz real va en el emulador; el otro dispositivo es una sesión real contra la API
desde la terminal.
1. **Como Owner:** la lista es real (3 cuentas) y la ficha de un Listener permite quitar y devolver `downloads.request`.
2. **Con el Listener en el otro dispositivo:**
   - Quitar las descargas cerró su stream en el mismo segundo.
   - Reconectado sin el permiso, el stream siguió abierto 75 s (más de dos revalidaciones): M1 cerrado de verdad.
   - Con el Listener en el emulador, el botón «Download» de los resultados externos apareció y desapareció en menos
     de 4 s, sin reiniciar.
   - Ascenderlo hizo aparecer «Server administration»; degradarlo la quitó.
   - Desactivarlo lo echó en menos de 3 s con «Your account has been disabled. Contact the administrator.»
   - Desactivado, el login responde igual que con una clave errónea (`auth.invalid_credentials`).
3. **Como Admin:**
   - la ficha de otro Admin y la del Owner muestran todo deshabilitado, con su motivo;
   - la propia dice «That's you».
4. **Cambio de contraseña en otro dispositivo:** echó al emulador en unos 3 s con «Your password was changed. Sign in
   again.»
5. **Audit log:** se ven las acciones con actor y destino. El cambio de contraseña guarda sólo
   `{"field":"password","changed":true}`, sin emails ni valores.

**Hallazgo del emulador, E1 (bajo):** la lista de usuarios no se volvía a pedir al entrar ni al volver de una ficha,
porque el subtítulo del perfil la mantenía viva. Mostraba un rol viejo mientras la ficha mostraba el actual.
- Arreglado en `44b340b7`: auditoría PASS, revisión PASS con cuatro bajos.
- Los bajos se cerraron en `ffb47f5e`:
  - refresco sólo si el proveedor ya estaba vivo, para no hacer dos GET al entrar en frío;
  - fuera la recarga redundante al volver de la ficha;
  - pruebas que cuentan las peticiones.
- Verificado en el emulador con un APK construido desde `336fa1d9`, que ya lleva `ffb47f5e`: asciendo a `prueba_a13`
  desde el otro dispositivo, vuelvo a entrar en la lista y sale como Admin.
- Cierre del tramo final:
  - re-auditoría de `7a030a51..HEAD`: PASS;
  - revisión de la prueba `1d556458`: PASS;
  - revisión de `ffb47f5e`: PASS;
  - compilación de Windows: correcta.

**Estado final de las cuentas:** igual que al empezar: las tres activas, `m24a-prueba` y `prueba_a13` como Listener, y
las descargas concedidas.

## M24a-3 · Invitaciones: revisión, auditoría e integración (2026-11-07)

**Piezas.**
- Servidor:
  - S1 código (`3656f948`) y 0062 (`720ffe39`);
  - S2 base del enlace (`974c9dc4`);
  - S3a/S3b crear, listar y revocar (`b72b0502`, `1ff13998`);
  - S4 preview (`b604b9c5`);
  - S5a/S5b register (`06be4a22`, `42b96961`);
  - S6a/S6b cupo y tope (`c74f26a2`, `576b11d6`);
  - S7 página (`0d88331b`);
  - S8a/S8b A4 y purga (`a12cd0c2`, `dd64c0ca`).
- Cliente: C1-C5 (`a341fd88`..`f0b12879`).

**Integración y concurrencia, todas contra `melora_ci`:**

| Prueba | Commit | Pruebas | Qué cubre |
|---|---|---|---|
| S3 | `9fd47d66` | 4 | crear, listar y revocar |
| I-a | `42b9c31f` | 7 | registro: primer alta real con `melora_app`, disparadores 0033/0035, sesión y tope |
| I-b | `28c2de05` | 5 | A4/N4 al desactivar y degradar, preview |
| I-c | `9f5e9ec1` | 14 | concurrencia: mismo código, ráfaga acotada, registro contra desactivar; con `-m concurrency` |
| I-d | `b42aed05` | 3 | rutas públicas sobre `create_app`, página sin escrituras y purga con el rol worker |

Ninguna encontró un defecto de producción.

**Primera ronda.**

| Ámbito | Revisión | Auditoría |
|---|---|---|
| Cliente | PASS con M1, M2 y bajos | PASS con B-S1..B-S3 |
| Servidor, registro | PASS con M1 (409 con código gastado bajo carrera) y bajos | — |
| Servidor, admin, página, A4 y purga | PASS con L1, L2 y menores | — |
| Admin y A4 | — | PASS con H1 (zone-id IPv6) y H2 (crear sin `issuer_can_offer`) |
| Superficie pública | — | **FAIL medio M1**: ráfaga paralela con código canjeable, Argon2 sin límite y login de todos sin servicio |

**Arreglos.**
- Cliente:
  - A `58ee6b40`;
  - B `4e6f751b`;
  - C `b2e99adc`;
  - D `73dc0608`, el aviso «cuenta creada» como aviso y no como error.
- Servidor:
  - R3 `f45aa83f`, zone-id;
  - R2 `57e6af70`, crear bajo bloqueo con la regla común;
  - R1a `4b7641a1`, 5/min por IP y reserva de intento antes de Argon2;
  - R1b `9c940832`, revalidación bajo bloqueo y `now()` de la base;
  - R4 `de4fb63a`, redacción de `invite` en cualquier punto;
  - R5 `385e8168`, coherencia del tope.
- Spec enmendada en `b521625d`.

**Segunda ronda, sobre todo lo escrito tras la primera.**
- Cliente:
  - re-revisión PASS; su bajo útil, el aviso pintado como error, se arregló en D;
  - re-auditoría PASS.
- Servidor:
  - re-revisión PASS con B1/B2, cerrados en R5;
  - re-auditoría **PASS**: M1 cerrado, Argon2 sólo tras una reserva, entre procesos `failed_attempts < max`.
- R5:
  - revisión PASS;
  - auditoría PASS.

**Restos:** mejoras §48d, puntos 1-16.

**Baterías antes del rebuild.**
- Unitaria del servidor: 7041 pasadas, 3 omitidas, exit 0.
- Cliente: 4187, exit 0.
- Integración completa: en curso.
- Compilación de Windows y APK: correctas.

### Rebuild, emulador y re-cierre de E1/E2 (2026-11-08)

**Integración completa:** 2572 pasadas, 1 omitida, exit 0 (1 h 41 min).

**Rebuild** de api y worker, con las imágenes anteriores guardadas como `:pre-m24a3`.
- 0062 quedó aplicada a `melora` y `healthz` responde 200.
- Comparé el código de las imágenes con el árbol: el md5 de los 453 ficheros coincide al quitar `\r` en los dos lados.
  La imagen guarda los CRLF del árbol de Windows.
- No quedan mutaciones de los agentes.

**Emulador §4.5:**
1. Crear una invitación de Listener: código de 26 caracteres en grupos de 4, Copy con «Link copied», y la ficha no
   vuelve a mostrar el enlace. El enlace sale como `http://127.0.0.1:8000/…` porque el entorno del owner define
   `MELORA_PUBLIC_URL`, que manda sobre la dirección del cliente (decisión de diseño). Desde el móvil esa dirección
   no sirve.
2. Página W1 en escritorio y W2 a ancho de móvil (375 px), las dos correctas. El Chrome del emulador no se usó:
   pide aceptar sus condiciones en el primer arranque.
3. «Accept invite» con el enlace entero → «Join 10.0.2.2 · joel invited you as a User» → el registro entra en la
   app. **Encontró E1.**
4. El mismo código, sin guiones → «This invite has already been used».
5. Revocar desde el Owner la quita de la lista y la vista previa responde `revoked`. Un Admin solo ve la opción
   «User» y solo ve sus invitaciones.
6. Desactivar al Admin revoca sus invitaciones (auditado `cause=issuer_lost_authority`, actor joel). **Encontró E2.**
   Después del arreglo se repitió por el camino del rol: pasar el Admin a Listener lleva la lista de 1 a 0 al volver.

**E1** (`e2e8babc`). El servidor omite `server_name` si no hay `MELORA_SERVER_NAME`, y el contrato lo declara
opcional. El cliente lo exigía y convertía un 200 en «Couldn't check the invite». Ahora usa el host de la URL del
servidor, con la misma regla que el chip del login. Prueba en rojo con la mutación. Revisión PASS y auditoría PASS,
con restos bajos en mejoras §48d.17-19.

**E2** (`f59cf803`). La ficha de usuario no invalidaba `adminInvitationsProvider`, así que la lista mostraba como
pendientes invitaciones ya revocadas. Prueba en rojo con la mutación, en móvil y en escritorio. Revisión PASS: los
tres caminos (rol, activo y permisos) pasan por `_refresh()`. Auditoría PASS: el proveedor es `autoDispose`, así que
no hace peticiones nuevas a quien no tiene `invitations.manage`. Resto bajo: la prueba cuenta peticiones y no
comprueba lo que se ve.

**Baterías finales:**
- Cliente: 4192, exit 0.
- Windows y APK compilados.
- El servidor no cambió después de la integración.

**Limpieza:**
- `m24a3-oyente` y `m24a3-admin` quedan desactivadas, porque aún no existe el borrado de cuentas.
- La base `melora` tiene 0 invitaciones canjeables.

### Añadido Share en 02b (D-338, ADR-0041, 2026-11-08)

- **`a8ed7e27`.** Añade `share_plus 13.3.1`, con licencia BSD-3 comprobada en el pub cache, y el botón Share en el
  móvil. Se comparte solo el enlace. Pruebas: 5, una de ellas vista en rojo.
  - Auditoría PASS. No añade permisos, y el `provider` y el `receiver` del plugin van con `exported="false"`.
  - Revisión PASS, con un hallazgo medio y cuatro bajos:
    - medio: dos pulsaciones abren dos hojas apiladas en Android;
    - bajo: la fila no estaba bajo el enlace, como pide 02b;
    - bajo: Copy no retiraba el error de Share;
    - bajo: una prueba de cancelación no comprobaba nada;
    - bajo: un marcador del ADR seguía pendiente.
- **`23a812dd`.** Añade la guarda `_isSharing`, con prueba en rojo.
- **`1ce4aa04`.** La fila queda bajo el enlace y el error bajo la fila. Copy retira el error y la prueba de
  cancelación pasa a llamarse por lo que comprueba. La prueba del orden se vio en rojo.
- **Re-revisión y re-auditoría de `a8ed7e27..1ce4aa04`:** las dos PASS. Queda solo un bajo de formato, corregido en
  el commit de cierre.
- **Emulador:**
  - Share abre la hoja del sistema («Sharing link», solo con el enlace).
  - Atrás la cierra sin dar error.
  - La pantalla coincide con 02b.
  - Las dos invitaciones de prueba quedaron revocadas, así que no hay ninguna canjeable.
- **Baterías:** cliente 4200 con exit 0. Windows compila con el plugin registrado.

**Lección:** los dos defectos estaban en la costura y solo podían salir en el entorno real. Todas las pruebas
llevaban `server_name` puesto y ninguna montaba la lista junto a la ficha. Es el mismo patrón que «pruebas con formas
reales».

## M24a-4 · Reset de contraseña por un admin (2026-11-08)

**Piezas** (spec §5.4): S0 (`/auth/reauth` devuelve 403 ante contraseña errónea), S1a (0063), S1b (emitir), S2
(canjear), S3 (defensas), S4 (página `/reset`), S5a (revocación A3), S5b (purga), C1a (hoja de reauth), C1b (fila y
enlace), C2 (pantalla de canje), dos pulidos de cliente, I1 (integración, 7) e I2 (concurrencia, 14).

**Revisión y auditoría, todas PASS:** cliente (revisión y auditoría), servidor en dos tramos de revisión, auditoría
de la parte de admin y auditoría de la superficie pública. Los restos bajos están en mejoras §48e.

**R1** (`af03c8cf`, encontrado por la auditoría de la superficie pública): la caducidad se calculaba con el reloj
de la app y se comprobaba con el de la base. Ahora la emisión y la revocación usan `now()` de Postgres. Re-revisión
y re-auditoría PASS.

**R2** (`c70df8f0`, encontrado por la batería de integración completa: 2578 pasadas, 1 fallida, 1 omitida):
`credential_reset` tiene columna `user_id` y no estaba en `USER_SCOPED_TABLES`. Se añade, con prueba de arquitectura
vista en rojo. Las 81 pruebas de integración que consumen el registro (borrado de usuario, registro, reset,
bootstrap, auditoría y avatar) pasan, y unit+arch dan 7141. Revisión PASS y auditoría PASS. Las dos señalan
informativos ya existentes: el docstring del registro cita consumidores que aún no existen, y al borrar a un admin la
cascada invalida sin auditar los resets que emitió.

Unit+arch falló **una vez** con 1 prueba sin identificar, y la salida no la nombraba. Cinco repeticiones seguidas
salieron verdes. Queda anotado como prueba inestable en mejoras §48e.20.

**Rebuild:** imágenes previas guardadas como `:pre-m24a4`, y 0063 aplicada a `melora`. El md5 de los 460 ficheros
de la imagen coincide con el árbol (quitando `\r` en los dos lados). `healthz` responde 200.

**Emulador §5.5, los cinco cumplidos:**
1. El Owner emite un reset a un Listener. Sale la hoja «Confirm it's you», porque su autenticación no era reciente
   (D-339), y después el enlace `…/reset#…` una sola vez, con «It expires in 24 hours». Una segunda emisión seguida
   ya no pide la contraseña. Antes de activar la cuenta, la ficha mostraba «Reset password» deshabilitado con
   «This account is disabled».
2. Página `/reset` a ancho de móvil: se ve el código y la barra termina en `/reset`. Si se recarga, el código ya no
   está, porque salió de la URL; la página sigue explicando los pasos (mejoras §48e.21).
3. «Reset password» en el login con el enlace entero y una contraseña nueva → vuelve al login con «Your password was
   changed…». La otra sesión del Listener (abierta desde la terminal) recibe 401 `auth.session_revoked` al momento.
   La contraseña nueva entra y la antigua da 401.
4. El primer código, sustituido por la segunda emisión, y el segundo, ya usado, dan el mismo error genérico: «This
   reset link isn't valid…».
5. Un Admin ve «Reset password» deshabilitado en el Owner, con «The owner can't be changed». El servidor responde
   403 `users.target_is_owner` aunque la reautenticación sea reciente. No había otro Admin para probar el caso de
   par; ese camino lo cubren las pruebas unitarias y I1.

**Incidente del orquestador:** al buscar «Sign out» pulsé «Sign out everywhere» en «Your account», que actúa sin
confirmación. Se cerraron las 40 sesiones de joel, incluida la «Windows PC» del owner. No se perdió ningún dato: hay
que volver a entrar en la app de Windows. Que ese botón actúe sin confirmación queda como pregunta de producto en
mejoras §48e.22.

**Limpieza:** `m24a3-oyente` vuelve a quedar desactivada (su contraseña cambió: está en el fichero de cuentas del
scratchpad). `m24a3-admin` se subió a Admin para el escenario 5 y vuelve a Listener desactivado. No queda ningún
reset vivo: hay 2 filas, una canjeada y otra revocada.

## M24a-5 · Borrar usuario (2026-11-08, en curso)

### S1 · Función `delete_user_account` (migración 0064)

| Commit | Pieza | Revisión | Auditoría |
|---|---|---|---|
| `eeaa8e9c` | S1a: migración y pruebas de arquitectura | PASS, 3 menores | PASS con C1 Media, C2, C3, C4 Bajas |
| `246147b5` | S1b: 18 pruebas en base; C2 aceptado en ADR-0039 | — | — |
| `3efab3d9` | R1: C1, C4, C3, ME013, época, pruebas | PASS, 1 Media (falta prueba) | PASS, L1 Baja |
| `f1e87995` | R2: distancia explícita contra `pg_current_xact_id()` | PASS, 1 Baja | PASS sin hallazgos |
| `532594fc` | Prueba de la fila confirmada por una transacción posterior | (en la de R2) | (en la de R2) |

**Lo que cambió por el camino:**
- **C1 (Media, auditoría):** una entrada `user` sin actor satisfacía A2 y vaciaba N1. Se cerró exigiendo
  `actor_user_id` y `actor_session_id`.
- **C2 (auditoría):** un `melora_app` comprometido puede reinsertar `app_user` tras el borrado. El owner lo aceptó
  como riesgo (ADR-0039, riesgos aceptados).
- **R1 rompió los savepoints:** la primera reconstrucción de la época del xid usaba `pg_snapshot_xmax`, que queda
  por debajo del xid de una subtransacción. Lo encontró test-verifier midiendo xmin = 6427358 frente a 6427357. Luego
  `age()` lo arregló, pero la auditoría vio que su referencia se fija en la primera llamada (L1), y R2 pasó a la
  distancia explícita.
- **Hallazgo de S1b:** el estado privado no bloquea el `DELETE` de `app_user`, porque va en cascada; la única FK
  `RESTRICT` es la de `audit_event`. Anotado en ADR-0039 §1.

**Mutaciones vistas en rojo:** `search_path` (arquitectura); A2 quitado (5 rojas); `search_path` con `public` y sin
calificar (A1); C1 (arquitectura); C4; `delta = 0` (savepoints); sin `pg_xact_status` (la fila posterior).

**Medido por el orquestador:** unitaria y arquitectura 7157; el fichero de la función 23 y `test_user_deletion` en
verde. Restos en mejoras §48f.

### S2-C1 (servidor y cliente)

| Commit | Pieza | Revisión | Auditoría |
|---|---|---|---|
| `b1ba5424` | S2a: 0065, GRANT `DELETE` en seis tablas (medido con `has_table_privilege`) | PASS | PASS, L2 Baja (anotada) |
| `4d4308be` | S2b: `user_deletion.py` sobre la función; núcleo común | PASS | PASS |
| `8f319c56` | S3a: `UserDeletionService`, código `account_deleted` | PASS, B-1, B-2 | PASS |
| `08ede2b6` | S3b: `DELETE /admin/users/{id}`; `delete` en la ficha | PASS | PASS |
| `fe143ae8` | S4: ataques reales en `attack_audit_triggers.py` | PASS | PASS |
| `7311ac8c` | R1a: B-1 (`DeletionRefused` → 500 sin `Retry-After`) y B-2 | PASS | PASS |
| `a64f2407` | R1b: L1 (la consola avisa a las sesiones) y B-4 | PASS | PASS |
| `dfcddf62` | I1: el servicio en base con `melora_app` (7) | — | — |
| `ad9f40d9` | I2: HTTP extremo a extremo y deriva de GRANT/FK (4) | — | — |
| `eb5df2cb` | C1a: `deleteUser` y la confirmación 07 / D07 | ver C1b | PASS |
| `69619a62` | C1b: cableado en la ficha con la reauth | **FAIL, M1 Media** | PASS |
| `425dae9f` | R1c: M1 (el atrás cerraba otra ruta) y B1 | PASS, 2 Minor | PASS |
| `13413650` | R1d: B2, fidelidad con el CSS | (en la de R1c) | PASS |
| `6d572b23` | R1e: la hoja bloqueada tras desmontar (regresión de R1c) | PASS, 2 Minor | PASS |
| `2fdbf4ce` | R1f: el error se informa; prueba del camino con reauth | PASS | PASS |

**Lo que encontraron:**
- **M1 (revisión de cliente):** en Android, el atrás cerraba la hoja con el `DELETE` en vuelo, y el `pop` a ciegas
  del navegador raíz quitaba otra ruta al llegar el 204.
- **El arreglo de M1 introdujo otra (R1e):** con la ficha desmontada, leer el `context` del `State` lanzaba, y con el
  `PopScope` la hoja ya no se podía cerrar. Lo vio la re-revisión.
- **B-1:** un rechazo de integridad salía como base caída y el cliente reintentaba para siempre.
- **L1:** la consola no avisaba a los streams del borrado.
- **Una prueba nueva era vacua respecto a su arreglo** (re-revisión de R1e): contestaba 204 y nunca entraba en la
  reauth. R1f la rehízo, y la primera mutación del agente siguió verde hasta rehacerla bien.
- **El script de ataques estaba roto** antes de S4: su `TRUNCATE` chocaba con `security_journal_entry`.

**Medido por el orquestador:** unitaria y arquitectura 7205; integración de borrado 21 + 7 + 4 en verde; ataques
con todas las promesas cumplidas; cliente 4285 y `analyze` limpio.

**B1, batería completa (2026-11-09).** Sobre `1f9d80fb` dio 2610 verdes y 4 rojas. Las cuatro eran pruebas
antiguas que afirmaban el estado anterior a M24a-5:
- la app sin DELETE en `listen`, `playlist` y `user_scheduler_state`, que 0065 sí concede;
- la versión del tombstone tomada del llavero, cuando 0064 la copia de `app_user`.

Se rehicieron en `b66bdbb8`. La del tombstone se vio en rojo quitando la rama `user_tombstone` de las versiones en
uso. Revisión y auditoría dieron PASS, y la limpieza del `finally` que pidió la revisión se aplicó antes del commit.
Los dos restos de la auditoría están en mejoras §48f, puntos 16 y 17. La batería sobre `b66bdbb8` dio **2614 verdes,
1 omitida y exit 0**.

**Rebuild (2026-11-09):**
- Imágenes anteriores guardadas como `:pre-m24a5`.
- 0064 y 0065 aplicadas a `melora` al arrancar la api; `alembic_version` = `0065_user_delete_grants`.
- `healthz` 200.
- `/data/instance` existe y se puede escribir.
- md5 de 464 ficheros idéntico entre imagen y árbol.

**Emulador §6.5 (2026-11-09, `melora`, con permiso del owner para borrar `m24a-prueba` y activar `m24a3-admin`):**

1. **Borrado desde «…».**
   - `m24a-prueba` se reactivó y se le sembraron 1 like, 1 escucha contada y 1 playlist con 1 pista.
   - Se abrió además una sesión aparte por la API.
   - El Owner la borró desde «…» → hoja de confirmación → reauth con contraseña.
   - La lista pasó de 5 a 4 cuentas.
   - La sesión de la API da 401 en `bootstrap` y en `refresh` (`auth.refresh_token_invalid`).
2. **Estado privado.** En la base quedan a 0 la fila `app_user`, las sesiones, los likes, las escuchas, la playlist y sus ítems. Las pistas siguen en 569 y los tombstones pasan de 4 a 5.
3. **Auditoría.** La app muestra «joel deleted account deleted-user:1GJP… (pseudonymized)», y las entradas anteriores de esa cuenta también aparecen seudonimizadas.
4. **Como Admin (`m24a3-admin`, activada y promovida para la prueba).**
   - Sobre el Owner, «Delete user…» sale desactivado con «The owner can't be changed», y pulsarlo no abre nada.
   - Sobre sí misma, sale desactivado con «That's you».
   - Sobre un oyente, sale activo.
   - El caso «otro Admin» no se vio en el emulador porque solo había un Admin. Lo cubren las pruebas de `can_act_on` y del widget.

   Al terminar, `m24a3-admin` volvió a quedar como oyente desactivada.

### M24a-6 · Traspaso de Owner (2026-11-09)

**Piezas:**

| Pieza | Commit | Qué es |
|---|---|---|
| S1a | `aaed6ca0` | servicio |
| S1b | `c3c24f06` | ruta |
| C1 | `f38e5edf` | hoja «Make owner» |
| I1a | `02da0a77` | integración del servicio |
| R1 | `8d21359f` | arreglos del servidor |
| R1c-a | `4dd0903d` | arreglos del cliente |
| R1c-b | `2e1db01c` | arreglos del cliente |
| I1b | `6de5f358` | integración de la ruta |
| I1c | `335d8af9` | concurrencia forzada |
| I1c-R | `160a29f8` | correcciones de I1c |

No hay migraciones. El contrato concreto está en `m24a-users.md` §7.1 (`aaf77232`, más la fila 429 en `39069f87`).

**Revisión y auditoría:**
- **Servidor.** La revisión dio FAIL por M1: el actor auditado salía como `admin` porque se cargaba después de degradar. Lo cerró R1, junto con:
  - el diario antes de `pg_notify`;
  - `to_digest` NULL;
  - `no-store`;
  - los nombres.

  La re-revisión dio PASS.
- **Cliente.** La revisión dio FAIL por dos hallazgos:
  - M1: faltaba el texto del motivo `target_not_active_admin`.
  - M2: la prueba del botón atrás no era nítida.

  Además hubo cuatro hallazgos bajos: cerrar al llegar el 204, el doble anuncio, el 429 y los 409 desconocidos. R1c-a y R1c-b los cerraron todos, y la re-revisión dio PASS.
- **Auditoría.** PASS sobre todo el diff y PASS en la re-auditoría de los arreglos. No hay vulnerabilidades confirmadas.
- **Pruebas de integración.**
  - La revisión de I1a e I1b dio PASS, con huecos anotados en mejoras §48g.8.
  - La revisión de I1c dio PASS. Su hallazgo medio, el `gather` sin tope, se cerró en I1c-R.

**Mutaciones vistas en rojo:**

| Mutación | Pruebas que caen |
|---|---|
| Promover antes de degradar | unitaria e I1a: `ux_app_user_single_owner` |
| Actor cargado después de degradar | unitaria de R1 |
| Llamar al servicio antes de verificar la contraseña | 4 unitarias de la ruta |
| Sin `PopScope` | prueba fuerte del botón atrás |
| Sin el caso del motivo | ficha de un Listener |
| No revocar las sesiones del entrante | I1b |
| Sin `FOR UPDATE` | I1c, medida por el orquestador sobre la versión final |

**Baterías:**
- servidor: unitaria y arquitectura 7240;
- integración completa: 2628, 1 omitida, exit 0, sobre `6de5f358`;
- integración del traspaso tras I1c-R: 18;
- cliente: 4319, con `analyze` limpio;
- compilan Windows y el APK.

**Rebuild:**
- imágenes `:pre-m24a6`;
- `healthz` 200;
- md5 de 466 ficheros idéntico entre imagen y árbol;
- `melora` sigue en 0065.

**Emulador §7.3 (`melora`, ida y vuelta autorizada por el owner):**
- `m24a3-admin` se activó y pasó a Admin. Como Owner, emití un reset sobre ella.
- **Contraseña errónea.** Aparece «That password isn't right», la hoja sigue abierta y no cambia nada.
- **Criterio 1.** Con la contraseña correcta:
  - sale «m24a3-admin is now the owner»;
  - `joel` aparece en la lista como «(you) Admin»;
  - sobre el nuevo Owner, «Delete user…» sale con «The owner can't be changed».
- **Criterio 2.** `m24a3-admin` inicia sesión y tiene las acciones de Owner, «Make owner» sobre `joel` incluida.
- **Criterio 3.** El reset emitido antes del traspaso quedó revocado.
- La auditoría registra `owner.transfer` con el actor como `owner`.
- **Vuelta atrás.** `m24a3-admin` devolvió el Owner a `joel` y volvió a ser oyente desactivada. El diario registra 2 `owner_transferred`.
- Al recibir el Owner se cierran todas las sesiones de quien lo recibe, así que la de Windows de `joel` también se cerró.
