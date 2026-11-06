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
| B4 | baja | El checkpoint no guarda la versión de la clave de su MAC | **Arreglar ya**, antes de que el formato se congele: `key_version` dentro de lo firmado | Las de ADR-0006 son neutras, salvo B3 y B4. La de ADR-0011 §6 debilita y está aceptada.
