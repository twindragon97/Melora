# ADR-0039: Administración de usuarios, invitaciones, reset de credencial y diario de seguridad (M24a)

- Status: Proposed
- Date: 2026-11-06
- Enmienda: ADR-0004 §8.2 (formato y espejo del diario), ADR-0006 §2 (índice de Owner tal como está), §3 y §5 (la caché
  con `NOTIFY` no se construye), §7 (formato del código), ADR-0009 §7 (tres eventos de cuenta se entregan efímeros),
  ADR-0011 §6 (dos páginas HTML públicas nuevas y un campo más en la previsualización). Lo que no se menciona sigue
  vigente.
- Origen: D-327, D-328, D-329 (con su enmienda), D-330; D-24, D-35, D-88, D-90, D-92, D-104, D-105, D-109.
  Estado medido: `docs/discovery/m24a-technical-state.md`. Preguntas: `docs/discovery/m24a-inventory.md` §4.
  Maquetas 1:1: `docs/design/m24a-mobile.html`, `docs/design/m24a-desktop.html`.

## Context

M24a lleva a la API lo que hoy sólo existe por consola (`create-user`, `delete-user`, `break-glass`) y añade lo que el
owner decidió en D-328: invitaciones de un solo uso, ficha de usuario con rol, estado, concesiones retirables y reset de
contraseña; traspaso de Owner; cambio de la propia contraseña y del propio email; nombre visible y avatar; y la pantalla
de auditoría de sólo lectura.

Casi todos los contratos están ya escritos (ADR-0006 §1-§8, §13 y §«Reconciliación»; ADR-0011 §6 y §«Reset de
credenciales»; ADR-0009 §7). Lo que falta decidir es lo que el esquema medido no permite hacer tal cual:

1. `melora_app` **no puede** borrar usuarios: le faltan `INSERT` en `user_tombstone`, `UPDATE` de seudonimización en
   `audit_event` y `DELETE` en siete tablas de `USER_SCOPED_TABLES`. Las dos primeras se le quitaron a propósito
   (`0009`, hallazgo I1 de M5b: con ellas podía borrar la atribución de un usuario **vivo**).
2. No existen `invitation`, el token de reset, las rutas públicas de registro, previsualización y canje, ni el diario de
   seguridad (D-104 lo hace nacer aquí, con su primer escritor).
3. `app_user.email` es `NOT NULL` con índice único (`0002:49,63`), y la pantalla de registro aprobada (D-329,
   `m24a-mobile.html:155-158`) no pide email.
4. ADR-0006 §5 prometía una caché de sesiones con `LISTEN/NOTIFY`. **No existe y no hace falta**: sesión y permisos se
   leen de la base en cada petición (`session_validation.py:137-159`, `permission_store.py:33-34`). Lo que falta es
   **avisar** al cliente.
5. Sin `MELORA_PUBLIC_URL` (opcional por la enmienda de D-329) el enlace de invitación tiene que usar la dirección con
   la que el cliente de quien invita llega al servidor, sin fiarse de `Host` ni de `X-Forwarded-*`.

## Decision

### 1. Borrado de usuario desde la API: función `SECURITY DEFINER` que ata seudonimizar a borrar

**Decisión.** Una función `delete_user_account(...)`, propiedad de `melora_owner`, `SECURITY DEFINER`,
`SET search_path = pg_catalog, public`, `REVOKE ALL … FROM PUBLIC` y `GRANT EXECUTE` sólo a `melora_app` (el worker no
la recibe). Hace **en una sola llamada**, y sólo si todo sale bien:

1. bloquea la fila del objetivo con `FOR UPDATE` y falla si no existe;
2. rechaza si es el único Owner (cuenta Owners **sin** filtrar por `status`, igual que `user_deletion.py:82-91`);
3. comprueba que la transacción en curso ya contiene la entrada `users.delete` con ese objetivo (el mecanismo exacto
   —por ejemplo, `occurred_at = transaction_timestamp()` si el disparador de sellado lo garantiza— lo fija la
   especificación y lo prueba);
4. obtiene o crea el tombstone (`INSERT … ON CONFLICT (subject_digest) DO NOTHING` y lectura), con
   `subject_digest`, `digest_key_version` y el seudónimo candidato que le pasa la aplicación;
5. seudonimiza la auditoría del objetivo (ADR-0006 §13.3, pasos 2-4);
6. borra la fila de `app_user`;
7. incrementa el contador del diario e inserta la fila espejo (§6);
8. devuelve el seudónimo, la generación y los recuentos de filas seudonimizadas.

**La propiedad que importa, y por qué la función no reabre I1:** la seudonimización y el borrado de la fila del usuario
ocurren en la misma llamada. Si el `DELETE` de `app_user` falla —por ejemplo porque queda estado privado que lo
referencia—, la llamada entera falla y no queda ningún usuario vivo seudonimizado. `melora_app` sigue **sin** poder
insertar tombstones ni hacer el `UPDATE` de seudonimización por su cuenta.

**Lo que sigue en Python** (`identity/user_deletion.py`, que pasa a servir a la CLI y a la API con el mismo código):

- autorización (`users.delete`, `canActOn` de ADR-0006 §2, reautenticación reciente de §8);
- calcular `subject_digest = HMAC-SHA256(k_tombstone, user_id)` y el seudónimo candidato. La clave vive en el llavero
  del proceso, no en la base: la función no puede calcularlos y **confía** en los valores que recibe. Es el mismo
  límite de confianza de hoy (quien tiene el llavero es la aplicación); lo que la función garantiza es la atadura del
  punto anterior, no la corrección del digest;
- escribir la entrada `users.delete` con `record` (estricto, no `best_effort_audit`), con el actor real: usuario y
  sesión, no `system`;
- borrar el estado privado recorriendo `USER_SCOPED_TABLES`;
- tras el commit, anexar al diario (§6).

**Orden.** `users.delete` → estado privado → función (tombstone → seudonimización → `app_user` → espejo). El estado
privado se borra **antes** del tombstone, al revés que la letra de ADR-0006 §13.3. Dentro de una sola transacción no
cambia nada observable, y lo que §13.3 protege —seudonimizar antes de borrar la fila del usuario— se mantiene.

**Privilegios nuevos de `melora_app`:** `DELETE` en `job_requester`, `user_scheduler_state`, `listen`, `playlist`,
`personalization_settings` y `recommendation_item`, que son datos del propio usuario; `INSERT/DELETE` en
`user_permission_grant`, que además hace falta para las concesiones (§4). **No** recibe `INSERT` en `user_tombstone` ni
`UPDATE` en `audit_event`.

**Descartado:**

- *Devolver los privilegios a `melora_app`*: reabre I1 tal cual (m5b §12.1 lo prohíbe).
- *Meter también los `DELETE` por tabla en la función*: obligaría a duplicar en SQL la lista de `USER_SCOPED_TABLES`, y
  la próxima tabla de usuario que alguien añada sólo al registro de Python rompería el borrado en producción. Con los
  `DELETE` en Python, una prueba de arquitectura basta para vigilar la deriva (abajo).
- *`ON DELETE CASCADE` desde `app_user`*: borra en silencio lo que una tabla nueva olvide declarar y no resuelve el
  tombstone ni la seudonimización.

**Pruebas que lo sostienen:**

- `test_the_application_role_cannot_pseudonymize_at_all` sigue igual y en verde.
- Con el rol `melora_app`: la función borra y seudonimiza; `INSERT INTO user_tombstone` y el `UPDATE` de
  seudonimización directos siguen denegados.
- Llamar a la función sobre un usuario con estado privado restante falla y no deja ninguna fila seudonimizada.
- Llamarla sin la entrada `users.delete` en la transacción falla.
- Llamarla sobre el único Owner falla.
- Prueba de integración: `melora_app` tiene `DELETE` sobre **cada** tabla de `USER_SCOPED_TABLES`.
- `scripts/attack_audit_triggers.py` gana el ataque I1 por la función: tombstone para un usuario vivo sin borrarlo. Debe
  fallar, y se comprueba que la prueba se pone en rojo si se quita el paso 6 de la función.

### 2. Invitaciones

Lo ya decidido no se reabre: secreto de 128 bits guardado sólo como hash, 7 días por defecto, `max_uses = 1`, consumo
atómico, rol acotado por quien invita (un Admin no invita Admins), sin SMTP (ADR-0006 §7), y las rutas y límites de
ADR-0011 §6.

**Tabla `invitation`** (migración nueva):

| Columna | Contenido |
|---|---|
| `id` | UUID |
| `code_hash` | `SHA-256` del código normalizado, `UNIQUE`. Sin sal ni Argon2: el código tiene 128 bits de entropía, así que no hay diccionario que proteger |
| `offered_role` | `listener` \| `admin` (CHECK; nunca `owner`) |
| `created_by_user_id` | FK a `app_user`, `ON DELETE CASCADE` |
| `created_at`, `expires_at` | caducidad |
| `max_uses`, `uses` | `max_uses = 1` por defecto; el CHECK impide `uses > max_uses` |
| `revoked_at` | revocación |
| `redeemed_by_user_id` | FK a `app_user`, `ON DELETE CASCADE`, nulo hasta el canje |
| `redeemed_at` | momento del canje |

- **Nunca** se guarda el código en claro, y la API lo devuelve **una sola vez**, al crear (la maqueta lo dice: «the link
  cannot be shown again»).
- **D-92 (invitaciones de un usuario borrado):** se borran **todas**, las que creó y aquella con la que se registró. Las
  dos FK son `ON DELETE CASCADE` y por eso la tabla **no** entra en `USER_SCOPED_TABLES`, cuyo formato es de una columna
  por tabla. La prueba de §1 «nada queda que referencie al usuario» la cubre la propia FK. Es una excepción
  documentada, no un descuido.
- **Retención de las terminales (D-92):** usadas, caducadas o revocadas se borran a los 30 días con un trabajo de
  mantenimiento del worker. La lista de administración muestra sólo las pendientes (D-328.1, Q-18).
- **Auditoría:** `invitations.create`, `invitations.revoke` e `invitations.redeem`; la fila de invitación no es el
  registro de auditoría.

**Formato del código.** 128 bits de un CSPRNG en base32 Crockford: 26 caracteres, sin distinguir mayúsculas, que se
muestran agrupados con guiones. Al leerlo se normaliza (mayúsculas, sin guiones ni espacios, alias `O→0`, `I/L→1`) antes
de calcular el hash. La maqueta (`m24a-mobile.html:120`) dibuja 16 caracteres en cuatro grupos: eso son unos 95 bits y
no cumple ADR-0006 §7, así que **la longitud real se aparta de la maqueta** (pregunta P-2 al owner, sólo visual).

**Rutas públicas.** Entran en la lista cerrada de ADR-0011 §6, en `interfaces/http/public_endpoints.py` y en el conjunto
exacto que vigilan `tests/architecture/test_session_enforcement.py:243-256` y AT-4
(`test_capability_declarations.py:43`):

| Ruta | Contenido | Límite |
|---|---|---|
| `POST /api/v1/invitations/preview` | Código en el cuerpo. `{ valid, server_name, offered_role, inviter_display_name }`; los tres últimos sólo si `valid`. Tiempo constante: la búsqueda es por hash, y una respuesta inválida no distingue entre inexistente, caducada, revocada o usada | 10/min por IP (ADR-0011) |
| `POST /api/v1/auth/register` | Código, `username`, contraseña y datos del dispositivo. Consume la invitación con el `UPDATE … WHERE uses < max_uses AND revoked_at IS NULL AND expires_at > now()` y crea el usuario con `offered_role` **en la misma transacción**. Responde lo mismo que `/auth/login` (crea sesión). Ante un código inválido, el error es genérico | 5/h por IP (ADR-0011) |
| `GET /invite/{código}` | Página HTML mínima de D-329, sin formulario y sin JavaScript (`m24a-desktop.html:244`) | 30/min por IP |

- `inviter_display_name` es **nuevo** respecto a ADR-0011 §6: la pantalla aprobada dice «joel invited you». Sólo lo ve
  quien tiene un código válido.
- **La página `/invite/{código}` no consulta la base.** No valida el código ni distingue válido de inválido, así que no
  es un oráculo de enumeración y no necesita tiempo constante. Sólo pinta «te han invitado», la dirección del servidor
  (§4), el código y los pasos. Lleva `Cache-Control: no-store`, `Referrer-Policy: no-referrer` y una CSP sin scripts.
- **El código va en la ruta de una URL**, contra el motivo de ADR-0011 («el token va en el cuerpo para que no acabe en
  logs»). Lo aceptó el owner en D-329, y el coste es acotado: el enlace ya viaja por un canal de mensajería elegido por
  quien invita, es de un solo uso y caduca. Mitigación: el registro de accesos de Melora **redacta** la ruta `/invite/*`.
  Un proxy delante (Cloudflare, M26) sí verá la URL, y queda dicho en la guía de despliegue.
- Las respuestas de error de `register` no revelan si el código existía. «El usuario ya existe» sí se dice, porque sólo
  puede verlo quien tiene un código válido.

### 3. Reset de credencial por un admin

Las rutas son las de ADR-0011 §«Reset de credenciales»: `POST /api/v1/admin/users/{user_id}/credential-reset`
(`users.manage` y reautenticación reciente) y `POST /api/v1/auth/credential-reset/redeem` (público, respuesta genérica).

- **Tabla `credential_reset`:** `id`, `user_id` (FK `ON DELETE CASCADE`), `token_hash` (SHA-256, `UNIQUE`),
  `created_by_user_id` (FK `ON DELETE CASCADE`), `created_at`, `expires_at`, `used_at`, `revoked_at`. El token tiene el
  mismo formato que el código de invitación (§2) y se devuelve **una sola vez**.
- **Caducidad: 24 h** por defecto, configurable. Es lo que dice la maqueta («It expires in 24 hours»), y un plazo más
  corto no da tiempo a entregarlo fuera de banda.
- **Un solo token vivo por usuario:** emitir uno nuevo revoca el anterior en la misma transacción.
- **Quién puede emitirlo:** sobre un Listener, `users.manage`; sobre un Admin, sólo el Owner (D-24); **sobre el Owner,
  nadie por la API**: es el break-glass por consola (D-328.5, ADR-0006). El objetivo tiene que estar `active`.
- **Canje:** consume el token de forma atómica, aplica la política de contraseña de ADR-0006 §4, **revoca todas las
  sesiones** del usuario (D-328.5), audita `users.credential_reset.redeemed` y escribe `credential_changed` en el
  diario (§6). **No crea sesión:** el cliente lleva a la pantalla de login, igual que tras cualquier «olvidé la
  contraseña».
- **Ruta pública nueva `GET /reset/{código}`**, página gemela de `/invite/{código}` y con las mismas reglas (sin base,
  sin JavaScript, ruta redactada en el registro). La maqueta construye el enlace `…/reset/<código>`
  (`m24a-mobile.html:205`, `m24a-desktop.html:184`), pero **la página no está maquetada** (pregunta P-3).
- **`credential_state` no se crea aquí.** Su escritor es la reconciliación tras restaurar (M25, D-104).

**Contradicción a resolver (pregunta P-1).** D-328.5 dice que las sesiones se cierran **al canjear**. La maqueta de
escritorio aprobada dice «Creating this link signs luis out of every device», o sea **al crear**. El ADR sigue la
decisión escrita (al canjear): cerrar al crear no protege de nada, porque la contraseña antigua sigue valiendo hasta el
canje y el usuario puede volver a entrar con ella.

### 4. URL pública del servidor (D-329 y su enmienda)

- **`MELORA_PUBLIC_URL` es opcional.** Si está, se valida al arrancar: URL absoluta, sin consulta ni fragmento, y
  `https`, salvo para direcciones privadas, donde se tolera `http` con aviso (D-48). Si no es válida, el servidor no
  arranca.
- **Sin la variable, el servidor no deriva ninguna dirección de la petición.** Al crear una invitación o un reset, el
  cliente de quien los crea manda en el cuerpo la dirección base con la que está conectado (`client_base_url`, la que
  guardó al añadir el servidor). El servidor la valida (mismas reglas, longitud acotada) y la usa **sólo** para componer
  el enlace de esa respuesta. No la guarda ni la manda a nadie más.

  Es seguro porque **el único destinatario del enlace es el actor autenticado que dio la dirección**: un valor
  manipulado sólo puede engañar a quien lo manipuló. `Host` y `X-Forwarded-*` no intervienen, y desaparece el envenenado
  de cabeceras.
- **Con la variable, gana la variable** y el campo del cliente se ignora.
- **La página `/invite/{código}`** (y `/reset/{código}`) muestra `MELORA_PUBLIC_URL` si está configurada. Si no, muestra
  el `Host` de la propia petición, validado con una sintaxis estricta (nombre o IP y puerto), escapado y sin
  almacenarse. Aquí no hay riesgo: se le enseña al navegador la dirección que él mismo usó.
- **Relación con D-109 y M26:** son cosas distintas. La confianza en el proxy inverso decide qué IP de cliente se cree
  (límites de tasa y lista de sesiones), no la URL pública. **Riesgo dicho:** detrás de un túnel de Cloudflare y sin
  M26, todas las peticiones públicas llegan desde la misma IP, así que el límite «5/h por IP» del registro pasa a ser
  global. Se acepta mientras se desarrolla en local (enmienda de D-329); **publicar la instancia antes de M26 lo deja
  como límite global**, y la guía de despliegue lo dice.

### 5. La propia contraseña y el propio email

- **`POST /api/v1/me/password`** con `{ current_password, new_password }`. La contraseña actual **es** la
  reautenticación (D-328.6): se verifica con el coste de ADR-0006 §4 y, si es correcta, se sella `session.reauth_at`,
  así que §4 y §8 quedan cumplidas a la vez sin una llamada previa a `/auth/reauth`. Después revoca **todas las demás**
  sesiones, conserva la actual, audita `users.password.changed` y escribe `credential_changed` en el diario. El límite
  de intentos fallidos es el del login por cuenta, para que la ruta no sirva para adivinar contraseñas con una sesión
  robada.
- **`PATCH /api/v1/me/email`** con `{ current_password, email }`. Igual que la contraseña: la actual es la
  reautenticación (maqueta 09b, «asks for password»). **No** revoca sesiones: el email no es una credencial de acceso en
  v1. Se audita como `{"field": "email", "changed": true}` sin valores (ADR-0006 §13.1) y no va al diario.
- **El email no está verificado y no se usa para nada operativo.** Sin SMTP (D-06, D-75) no hay forma de comprobar que
  es de quien lo escribe. Por eso: no sirve para iniciar sesión (el login es por `username`), no recupera la cuenta y no
  se le manda nada. Es un dato de contacto que ve el administrador, y la UI no lo presenta como verificado.
- **`PATCH /api/v1/me/profile`** para `display_name`: sin reautenticación, auditado como hecho sin valores.

### 6. Diario de seguridad (D-104, D-105): nace aquí

**El medio no cambia.** La copia autoritativa es `/data/instance/security-journal/journal.jsonl` (ADR-0004 §8.2), en el
volumen `instance`, que `api` monta en escritura y `worker` en sólo lectura (`docker-compose.yml:273,354`). En la base
hay un espejo transaccional.

**Un solo formato y un solo contador.** ADR-0004 tiene dos formatos para el mismo fichero: §8.2 con `generation` y
`sha256`, y §«Security Reconciliation Journal» con `security_sequence`, `previous_hash` y `entry_hash`. Se unifican en
la versión `v: 1`, que es el formato de §8.2 más el encadenado de D-90:

```
{"v":1,"kind":"<tipo>","instance_id":"<uuid>","generation":<n>,"at":"<RFC 3339 UTC>",
 "subject_digest":"<hex>","digest_key_version":<n>,"payload":{...},"prev":"<sha256 de la línea anterior>","sha256":"<hex>"}
```

`generation` **es** la `security_sequence` de D-88: un único entero monótono de instancia para **todos** los tipos, no
sólo para los borrados. Así la señal S2 de ADR-0004 §8.3 (`H_db < J_max`) detecta también una restauración posterior a
un cambio de rol o una desactivación, que §8.3 reconocía como hueco («Qué queda abierto» 11).

**El sujeto es siempre un digest.** En todos los tipos, `subject_digest = HMAC-SHA256(k_tombstone, user_id)`; nunca el
`user_id`. ADR-0004 decía «el `user_id` opaco» para los tipos que no son borrados, pero el diario es append-only y no
caduca: un `role_changed` con el `user_id` en claro seguiría enlazando a esa persona después de borrarla, y ninguna
seudonimización puede tocar el fichero. La reconciliación (M25) ya calcula digests de los usuarios restaurados para
§13.4, así que no le cuesta nada.

**Tipos de M24a**, con el estado completo y no la diferencia, para que reaplicar sea idempotente y gane el más reciente
por sujeto y dimensión (ADR-0004):

| `kind` | Operación | `payload` |
|---|---|---|
| `journal_initialized` | primera escritura de la instancia | `{}` |
| `user_deleted` | §1 | `{"tombstone": {…}}`, copiado de `user_tombstone` como en §8.2 |
| `user_disabled` / `user_enabled` | desactivar o reactivar | `{}` |
| `role_changed` | cambio de rol | `{"role": "listener" \| "admin"}` |
| `permissions_changed` | concesiones retirables (D-35, D-328.3) | `{"revoked": ["downloads.request", …]}`: el conjunto completo tras el cambio |
| `owner_transferred` | §8 | `{"to_digest": "<hex>"}`; el sujeto es el Owner saliente |
| `credential_changed` | contraseña propia, canje de reset y break-glass | `{"via": "self" \| "admin_reset" \| "break_glass"}` |

`tombstones_overridden` sigue siendo de la restauración histórica. **La desvinculación de Last.fm
(`external_account_unlinked`) no entra:** su operación es de M21, pero el que la reaplica es M25. Se añade en M25 junto
a su lector, siguiendo D-105. Nunca hay en el diario contraseñas, hashes, tokens, emails ni usernames (D-88).

**Espejo en la base.** `tombstone_journal_entry` se generaliza en `security_journal_entry(generation PK, kind,
subject_digest, digest_key_version, tombstone_id NULL → user_tombstone, payload jsonb, journaled_at NULL)`, y el contador
de fila única `deletion_generation` se llama `journal_generation` en `security_journal_state`, junto a `instance_id`.
Las dos tablas de §8.2 nunca llegaron a crearse (`0007:13-16`), así que no hay nada que migrar. Es un nombre nuevo, y m5b
§2.3 pedía no inventar vocabulario; se hace porque el nombre antiguo describe sólo uno de los ocho tipos.

**Escritor único.** Un módulo de plataforma (la especificación lo nombra) es el **único** que escribe en el fichero y
en el espejo. Hay una prueba de arquitectura que lo vigila. El protocolo es el de ADR-0004 §8.2:

1. **Comprobación previa** de que el diario es escribible y de que `k_tombstone` está disponible. Si falla, la
   operación de seguridad **no empieza** y responde `503` con un `code` estable.
2. En la transacción de la operación: `journal_generation += 1`, fila espejo con `journaled_at = NULL`, y commit.
3. Anexar al fichero con bloqueo exclusivo, `O_APPEND` y `fsync`.
4. Marcar `journaled_at`.

Las filas que queden pendientes (caída entre 2 y 3) se anexan al arrancar y periódicamente, en orden de `generation`.
Mientras tanto se muestra una alarma de salud. Como varios `api` comparten el fichero, el bloqueo de fichero más la
comprobación de `journaled_at` bajo `FOR UPDATE` evitan los duplicados.

**Checkpoint (D-90): se escribe desde M24a.** Tras cada anexado se guardan `last_generation`, `last_sha256` y su MAC,
con una clave derivada del llavero, en el volumen `keyring`, que `api` monta en escritura
(`docker-compose.yml:280`). Es lo único que detecta un truncado del final. Si se escribe más tarde, todo lo anterior
queda sin protección. **Su validación completa** (S1-S5 y la reconciliación) **es de M25.** M24a sólo añade al arranque
la señal S4: si el espejo dice que el diario existe y el fichero falta, es ilegible o es de otra instancia, el servidor
falla cerrado.

**Relación con `audit_event`.** Son dos registros distintos con propósitos distintos. La auditoría es para personas, se
seudonimiza, caduca y se restaura con el volcado. El diario es para la reconciliación: sobrevive a la restauración, no
caduca y no lleva identidad. Cada operación escribe en los dos, en la misma transacción.

**El break-glass** pasa a escribir `credential_changed`: el procedimiento existe desde M5b y cambia una credencial.

### 7. Propagación al cliente

Se usan los nombres del catálogo de ADR-0009 §7, no nombres nuevos:

| Evento | Cuándo | Qué hace el cliente |
|---|---|---|
| `account.permissions_changed { permissions_version }` | cambio de rol o de concesiones | relee `/me/bootstrap`, rehace menús y acciones; el servidor cierra el stream (ADR-0009 §3) y el cliente lo reabre |
| `account.status_changed { status: "disabled" }` | desactivación | descarta la sesión local y vuelve a «Authentication required» con un texto que diga que la cuenta se desactivó |
| `session.revoked { session_id, reason_code }` | revocación en cascada: contraseña, reset, traspaso de Owner, borrado, «cerrar todas» | si el `session_id` es el suyo, vuelve al login; si es otro, actualiza la lista de sesiones |

- **Entrega efímera por `pg_notify` dentro de la transacción del cambio**, el mismo patrón que `account.link_changed`
  (`library/playlist_import_notify.py`, `realtime/listener.py`). ADR-0009 los marcaba como durables, pero no hace falta:
  la verdad está en la base. Una petición con sesión revocada recibe `SESSION_REVOKED`, `/events` revalida cada 30 s
  (`event_stream.py:51,196-207`) y al reconectar se relee `/me/bootstrap`. El aviso sólo adelanta lo que ya iba a pasar.
- **ADR-0006 §3 y §5 se enmiendan:** la caché de sesiones con `NOTIFY` no se construye. La revocación ya es efectiva en
  la siguiente petición, porque todo se lee de la base, y el requisito de D-328.10 («al momento, como Jellyfin») lo
  cumple el aviso.
- **Defensa en profundidad:** el servidor rechaza igualmente cualquier acción que el cliente siga ofreciendo (D-05).

### 8. Traspaso de Owner

- Exclusivo del Owner, con reautenticación reciente. La contraseña en el diálogo «Make owner» sella `reauth_at`, igual
  que en §5 (D-328.4). El destino tiene que ser **Admin y `active`**.
- **Una transacción:** `FOR UPDATE` sobre las dos filas en orden de `id` (para no interbloquear) → degradar al Owner
  actual a `admin` → promover al destino a `owner` → `permissions_version` de ambos incrementado → revocar las sesiones
  del **nuevo** Owner (ADR-0006 §2) → `owner.transfer` en la auditoría → `owner_transferred` en el diario →
  `pg_notify`.
- **El orden degradar-y-promover es obligatorio.** El índice único real (`0003`) es incondicional sobre `status`, no
  `WHERE … AND status = 'active'` como dice ADR-0006 §2: «como máximo un Owner, activo o no»
  (`user_deletion.py:82-91`). Promover primero viola el índice. ADR-0006 §2 se enmienda para describir el índice tal
  como está.
- El Owner no se puede borrar ni desactivar (D-328.4); `canActOn` lo deniega con un motivo estable.

### 9. Avatar

- **No es artwork de la pool.** La pool es compartida y sobrevive al borrado del usuario (D-24). El avatar es
  `UserPrivateState` y muere con él.
- **Almacén:** el mismo volumen de carátulas (`/data/artwork`, que `api` monta en escritura), en un subárbol propio
  `avatars/` ajeno a la tabla `artwork`. Se descarta un volumen nuevo: añadiría despliegue sin necesidad.
- **Tabla `user_avatar`:** `user_id` PK y FK, `file_key` aleatorio (nunca el `user_id`), `content_type`, `width`,
  `height`, `bytes`, `updated_at`. Entra en `USER_SCOPED_TABLES`. El fichero se borra **después** del commit; un
  barrido periódico borra los huérfanos.
- **Validación:** subida de hasta **2 MB** (lo dice el prototipo, «PNG or JPG, up to 2 MB»), con el límite aplicado al
  leer el cuerpo y no después. Tipo detectado por contenido, no por la cabecera. Sólo PNG y JPEG. Tope de píxeles
  decodificados para evitar bombas de descompresión. Se decodifica con Pillow (ADR-0029, sin dependencia nueva), se
  recorta a cuadrado, se reescala a 512 px y se **recodifica**: así se eliminan los metadatos (EXIF con GPS) y cualquier
  carga escondida.
- **Lectura:** `GET` autenticado del avatar propio, y de otros usuarios con `users.read`. No es material de
  reproducción, así que no lleva ticket (ADR-0006 §9).

### 10. Migraciones y privilegios

A partir de `0055`, una pieza por migración. Cada función nueva lleva `SET search_path` (lección de `0009`) y
`REVOKE … FROM PUBLIC`.

| Migración | Contenido | GRANT a `melora_app` | GRANT a `melora_worker` |
|---|---|---|---|
| `0055` | `invitation` y `credential_reset` | `S/I/U/D` en ambas | `DELETE` en `invitation` (purga de 30 días) y `S` |
| `0056` | `app_user.email` nullable, si P-4 lo confirma; el índice único sobre `lower(email)` no cambia, porque los nulos no chocan | — | — |
| `0057` | `security_journal_state` (fila única) y `security_journal_entry` | `S/I/U` (`U` sólo para `journaled_at` y el contador) | ninguno |
| `0058` | `delete_user_account(...)` `SECURITY DEFINER` | `EXECUTE` | ninguno |
| `0059` | `DELETE` de `melora_app` en las seis tablas de §1 e `I/D` en `user_permission_grant` | según §1 | — |
| `0060` | `user_avatar` | `S/I/U/D` | ninguno |

- Las acciones de auditoría nuevas se declaran como **tupla literal** con el nombre que busca la prueba de arquitectura:
  `users.disable`, `users.enable`, `users.role.change`, `users.permissions.change`, `users.password.changed`,
  `users.email.changed`, `users.profile.changed`, `users.credential_reset.issued`,
  `users.credential_reset.redeemed`, `invitations.create`, `invitations.revoke`, `invitations.redeem` y
  `owner.transfer`.
- Las tablas nuevas que referencian `app_user` entran en el `TRUNCATE` de `tests/integration/test_owner_bootstrap.py`.
- Las piezas que añaden migración ejecutan la batería de integración completa (`.claude/rules/server.md`).

## Rationale

- **§1** es la forma más pequeña de dar a la API el borrado sin devolver el privilegio cuyo abuso se demostró en M5b. Lo
  peligroso —tombstone y seudonimización— queda en la base y atado al borrado de la fila. Lo que no es peligroso —borrar
  datos propios del usuario— se queda donde ya vive el registro de tablas y su prueba de deriva.
- **§2 y §3** no añaden mecanismos nuevos: concretan en tablas lo que ADR-0006 y ADR-0011 ya decidieron, y la única
  superficie nueva (las dos páginas HTML) se diseña para no saber nada de la base.
- **§4** elimina el problema de las cabeceras en lugar de mitigarlo: la dirección la aporta el único interesado en que
  sea correcta.
- **§6** fija el formato una sola vez y antes de que exista una sola línea, que es lo que D-105 pedía por ser
  append-only. Unificar el contador hace la detección de restauraciones más fuerte sin coste.
- **§7** usa el canal que ya existe y no construye una caché que el código ya no necesita.

## Consequences

**Positivas**

- La CLI y la API borran con el mismo código y las mismas garantías.
- El diario nace completo (escritor, espejo, encadenado y checkpoint), y M25 sólo tiene que leerlo.
- Ninguna ruta pública nueva sirve para enumerar códigos o cuentas.

**Negativas y riesgos**

- La función confía en el digest que le pasa la aplicación. Un digest erróneo no se detecta hasta la reconciliación.
- El código viaja en la ruta de una URL, contra el criterio general de ADR-0011, y lo verá cualquier proxy.
- Detrás de un túnel y sin M26, los límites por IP de las rutas públicas son globales.
- Escribir el checkpoint en el volumen del llavero amplía lo que `api` escribe allí, que hasta ahora era sólo la clave
  generada en el primer arranque.
- La comprobación previa del diario convierte un volumen `instance` roto en un `503` para todas las operaciones de
  seguridad. Es intencionado: fallo cerrado.
- Entre el commit y el anexado queda la ventana residual de ADR-0004 §8.2, ahora para los ocho tipos.

## Preguntas para el owner (producto o visual)

- **P-1.** Reset: ¿se cierran las sesiones al **crear** el enlace (texto de la maqueta de escritorio) o al **canjearlo**
  (D-328.5)? El ADR asume al canjear.
- **P-2.** El código de invitación y de reset tiene 26 caracteres, no los 16 que dibuja la maqueta. Es necesario para los
  128 bits de ADR-0006 §7.
- **P-3.** La página `/reset/{código}` no está maquetada. El ADR propone la gemela de `/invite/{código}`.
- **P-4.** El registro aprobado no pide email, pero hoy es obligatorio y único. ¿Email opcional al registrarse y editable
  después (migración `0056`), o se añade un campo de email al registro?

## Validation / revisit trigger

- Las pruebas de §1, incluido el ataque I1 por la función, en rojo al quitar la atadura y en verde con ella.
- El conjunto exacto de rutas públicas contiene las cinco nuevas y nada más.
- Revisar §4 y los límites por IP al cerrar M26 (D-109).
- Revisar §6 si M25, al implementar la lectura, encuentra que algún `payload` no basta para reaplicar.
