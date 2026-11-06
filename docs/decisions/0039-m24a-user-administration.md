# ADR-0039: Administración de usuarios, invitaciones, reset de credencial y diario de seguridad (M24a)

- Status: Proposed
- Date: 2026-11-06
- Enmienda: ADR-0004 §8.2 (formato y espejo del diario), ADR-0006 §2 (índice de Owner tal como está; reglas sobre uno
  mismo), §3 y §5 (la caché con `NOTIFY` no se construye), §7 (formato del código), ADR-0009 §7 (tres eventos de cuenta
  se entregan efímeros), ADR-0011 §6 (dos páginas HTML públicas nuevas y un campo más en la previsualización). Lo que no
  se menciona sigue vigente.
- Origen: D-327, D-328, D-329 (con su enmienda), D-330, D-331; D-24, D-35, D-88, D-90, D-92, D-104, D-105, D-109.
  Estado medido: `docs/discovery/m24a-technical-state.md`. Preguntas: `docs/discovery/m24a-inventory.md` §4.
  Maquetas 1:1: `docs/design/m24a-mobile.html`, `docs/design/m24a-desktop.html`.
- Revisión 2026-11-06: incorpora la auditoría de diseño `docs/quality/m24a-review-audit.md` (A1-A4, H1, B1-B8) y las
  respuestas del owner de D-331 (P-1 a P-4). Retira la variante W3 de la página de invitación (§2), pendiente de que el
  owner lo confirme.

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
   `m24a-mobile.html:155-158`) no pide email. D-331.4: pasa a ser opcional y sigue siendo único cuando existe.
4. ADR-0006 §5 prometía una caché de sesiones con `LISTEN/NOTIFY`. **No existe y no hace falta**: sesión y permisos se
   leen de la base en cada petición (`session_validation.py:137-159`, `permission_store.py:33-34`). Lo que falta es
   **avisar** al cliente.
5. Sin `MELORA_PUBLIC_URL` (opcional por la enmienda de D-329) el enlace de invitación tiene que usar la dirección con
   la que el cliente de quien invita llega al servidor, sin fiarse de `Host` ni de `X-Forwarded-*`.

## Decision

### 1. Borrado de usuario desde la API: función `SECURITY DEFINER` que ata seudonimizar a borrar

**Decisión.** Una función `delete_user_account(...)`, propiedad de `melora_owner` y `SECURITY DEFINER`, con:

- **`SET search_path = pg_catalog, pg_temp`** y **todos** los objetos calificados con `public.` (A1). Con
  `pg_catalog, public` —la primera versión de este ADR—, `melora_app`, que hereda `TEMPORARY` de `PUBLIC`, podía
  sombrear `app_user` con una tabla temporal: la función habría borrado la fila sombra y seudonimizado a un usuario vivo,
  que es I1 otra vez. Es la norma que ya fija `0008:69-71`. Además, `REVOKE TEMPORARY ON DATABASE … FROM PUBLIC`, salvo
  que una pieza demuestre que algo legítimo lo usa.
- `REVOKE ALL … FROM PUBLIC` y `GRANT EXECUTE` sólo a `melora_app`. El worker no la recibe.

Hace **en una sola llamada**, y sólo si todo sale bien:

1. bloquea la fila `public.app_user` del objetivo con `FOR UPDATE` y falla si no existe;
2. rechaza si es el único Owner. Cuenta los Owners **sin** filtrar por `status`, igual que `user_deletion.py:82-91`;
3. **comprueba que la transacción en curso ya contiene la entrada `users.delete`** (A2), con estas condiciones:
   - la fila la ha escrito la propia transacción, incluidas sus subtransacciones. La comparación con
     `transaction_timestamp()` de la primera versión era una heurística. El mecanismo se basa en `xmin`: por ejemplo,
     `xmin = pg_current_xact_id()::xid` para la transacción principal, más el caso de los savepoints, en el que una
     fila visible cuyo `xmin` está «en curso» sólo puede ser nuestra. La especificación lo fija y lo prueba **con y sin
     savepoint**;
   - `action = 'users.delete'` y `target_user_id` igual al objetivo;
   - si quien llama es `melora_app` (`session_user`), `actor_kind = 'user'`, nunca `system`. Sólo el camino de consola,
     con `melora_owner`, escribe actor `system`;
4. **lee el digest guardado en `app_user`** (`subject_digest`, `digest_key_version`; ver H1 más abajo), no uno que le
   pase la aplicación;
5. **inserta el tombstone y falla si ya existe** uno con ese `subject_digest` (H1). En el borrado normal no puede existir:
   el digest es único entre usuarios vivos y no puede coincidir con un tombstone (abajo). El caso de ADR-0006 §13.3 de
   «usuario resucitado y borrado otra vez», que reutiliza el tombstone, sólo se da tras restaurar y lo resuelve la
   reconciliación de M25 por su propio camino, no esta función. El seudónimo candidato lo genera la aplicación;
6. seudonimiza la auditoría del objetivo (ADR-0006 §13.3, pasos 2-4);
7. borra la fila de `public.app_user`;
8. incrementa el contador del diario e inserta la fila espejo (§6);
9. devuelve el seudónimo, la generación y los recuentos de filas seudonimizadas.

**La propiedad que importa, y por qué la función no reabre I1:** la seudonimización y el borrado de la fila del usuario
ocurren en la misma llamada y sobre objetos calificados. Si el `DELETE` de `app_user` falla —por ejemplo porque queda
estado privado que lo referencia—, la llamada entera falla y no queda ningún usuario vivo seudonimizado. `melora_app`
sigue **sin** poder insertar tombstones ni hacer el `UPDATE` de seudonimización por su cuenta.

**H1: el digest vive en `app_user` y no se recibe como parámetro.** Si la función confiara en el `subject_digest` que le
llega, la aplicación (o quien la controle) podría plantar el tombstone de un usuario vivo con el digest de otro, o
mezclar a dos usuarios. Por eso:

- `app_user` gana `subject_digest` y `digest_key_version`. La aplicación los calcula al **crear** el usuario (registro
  por invitación, `create-user`, bootstrap del Owner), porque `k_tombstone` vive en el llavero y no en la base.
- Hay un índice único sobre `subject_digest`.
- Un disparador los hace **inmutables** una vez escritos, y rechaza al insertar un digest que ya exista en
  `user_tombstone`. Ese disparador es una función `SECURITY DEFINER` con el mismo `search_path` que la de borrado.
- Las cuentas que ya existen se rellenan en la fase de preparación de `api`, antes de servir tráfico, porque una
  migración no tiene la clave. La columna nace nula, y la función de borrado **falla** sobre un usuario sin digest.
- El diario (§6) toma de aquí el sujeto de **todos** sus tipos, así que no hay dos fuentes del mismo digest.

Lo que la base sigue sin poder comprobar es que el digest guardado al crear sea el HMAC correcto. Ese límite de confianza
se queda en la creación, que es un único punto, y no se reabre en cada borrado.

**Lo que sigue en Python** (`identity/user_deletion.py`, que pasa a servir a la CLI y a la API con el mismo código):

- autorización: `users.delete`, `canActOn` de ADR-0006 §2 con las reglas de §8 de este ADR, y reautenticación reciente
  de ADR-0006 §8;
- generar el seudónimo candidato;
- escribir la entrada `users.delete` con `record` (estricto, no `best_effort_audit`), con el actor real: usuario y
  sesión, no `system`;
- borrar el estado privado recorriendo `USER_SCOPED_TABLES`;
- tras el commit, anexar al diario (§6).

**Orden.** `users.delete` → estado privado → función (tombstone → seudonimización → `app_user` → espejo). El estado
privado se borra **antes** del tombstone, al revés que la letra de ADR-0006 §13.3. Dentro de una sola transacción no
cambia nada observable, y lo que §13.3 protege —seudonimizar antes de borrar la fila del usuario— se mantiene.

**Privilegios nuevos de `melora_app`:**

- `DELETE` en `job_requester`, `user_scheduler_state`, `listen`, `playlist`, `personalization_settings` y
  `recommendation_item`, que son datos del propio usuario;
- `INSERT/DELETE` en `user_permission_grant`, que además hace falta para las concesiones (§8).

**No** recibe `INSERT` en `user_tombstone` ni `UPDATE` en `audit_event`.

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
- **Ataque de la tabla temporal sombra** (A1): crear una `pg_temp.app_user` con la fila del objetivo y llamar a la
  función. El ataque debe fallar sin seudonimizar nada, y la prueba **se ve en rojo** con `search_path = pg_catalog,
  public`. Va también a `scripts/attack_audit_triggers.py`.
- Llamar a la función sobre un usuario con estado privado restante falla y no deja ninguna fila seudonimizada.
- Llamarla sin la entrada `users.delete`, con la entrada de otra transacción, con otro objetivo o con actor `system`
  desde `melora_app` falla. Con la entrada escrita dentro de un savepoint, funciona.
- Llamarla sobre el único Owner, sobre un usuario sin digest o con un tombstone ya existente falla.
- Cambiar `subject_digest` de un usuario existente falla, e insertar un usuario con el digest de un tombstone también.
- Prueba de integración: `melora_app` tiene `DELETE` sobre **cada** tabla de `USER_SCOPED_TABLES`.
- `scripts/attack_audit_triggers.py` gana el ataque I1 por la función (tombstone para un usuario vivo sin borrarlo).
  Debe fallar, y se comprueba que la prueba se pone en rojo si se quita el paso 7 de la función.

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
| `link_base_url` | la base con la que se compuso el enlace (§4, B5), para mostrarla y auditarla |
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
- **Auditoría:** `invitations.create`, `invitations.revoke` e `invitations.redeem`. La fila de invitación no es el
  registro de auditoría.
- **El emisor tiene que seguir pudiendo invitar** (A4). Una invitación no puede sobrevivir a la autoridad de quien la
  emitió. Por eso se hacen las dos cosas, como defensa en profundidad:
  - `register`, bajo `FOR UPDATE` sobre la invitación y el emisor, exige que el emisor siga `active`, que conserve
    `invitations.manage` y que su rol **actual** cubra `offered_role` (una invitación de Admin requiere que el emisor
    siga siendo Owner);
  - desactivar a un usuario, cambiarle el rol o hacer un traspaso de Owner que lo degrade revoca sus invitaciones
    pendientes en la misma transacción.

**Formato del código (D-331.2).** 128 bits de un CSPRNG en base32 Crockford: 26 caracteres, sin distinguir mayúsculas.
Se muestran agrupados con guiones y con botón de copiar. Al leerlo se normaliza (mayúsculas, sin guiones ni espacios,
alias `O→0`, `I/L→1`) antes de calcular el hash. Las maquetas dibujan 16 caracteres: el owner aceptó la diferencia, y el
texto de las maquetas se corrige.

**Rutas públicas.** Entran en la lista cerrada de ADR-0011 §6, en `interfaces/http/public_endpoints.py` y en el conjunto
exacto que vigilan `tests/architecture/test_session_enforcement.py:243-256` y AT-4
(`test_capability_declarations.py:43`):

| Ruta | Contenido | Límite |
|---|---|---|
| `POST /api/v1/invitations/preview` | Código en el cuerpo. Devuelve `{ valid, server_name, offered_role, inviter_display_name, reason }`. Los tres del medio sólo si `valid`; `reason` lo explica abajo. Búsqueda por hash | 10/min por IP (ADR-0011) |
| `POST /api/v1/auth/register` | Código, `username`, contraseña y datos del dispositivo. Bajo `FOR UPDATE`, comprueba al emisor (A4), consume la invitación con el `UPDATE … WHERE uses < max_uses AND revoked_at IS NULL AND expires_at > now()` y crea el usuario con `offered_role` y su digest (§1) **en la misma transacción**. Responde lo mismo que `/auth/login` (crea sesión). Ante un código inválido, el error es genérico | 5/h por IP (ADR-0011) |
| `GET /invite/{código}` | Página HTML mínima de D-329, sin formulario y sin JavaScript (`m24a-desktop.html:244`) | 30/min por IP |

- `inviter_display_name` es **nuevo** respecto a ADR-0011 §6: la pantalla aprobada dice «joel invited you». Sólo lo ve
  quien tiene un código válido.
- **Qué dice `/invitations/preview` de un código que no vale.** Con un código que **no existe**, la respuesta es
  `valid: false` sin motivo, la misma que cualquier código inventado, así que no hay oráculo. Con un código que existe
  pero está **caducado, revocado o usado**, devuelve `reason: "expired" | "revoked" | "used"`. Esto no añade enumeración:
  para recibir el motivo hay que tener un código real de 128 bits. Es lo que permite a la app decir «This invite has
  expired or was revoked» (ver W3).
- **La página `/invite/{código}` no consulta la base.** No valida el código contra la base ni distingue válido de
  inválido, así que no es un oráculo de enumeración y no necesita tiempo constante. Sólo pinta «te han invitado», la
  dirección del servidor (§4), el código y los pasos. Reglas (B6):
  - si el código no cumple el alfabeto y la longitud de Crockford (26 caracteres tras normalizar), la página no lo
    repite y muestra la variante genérica;
  - cabeceras: `Cache-Control: no-store`, `Referrer-Policy: no-referrer`, `X-Content-Type-Options: nosniff` y una CSP
    sin scripts con `frame-ancestors 'none'`;
  - el `GET` no tiene efectos: ni escribe en la base ni consume nada. Una prueba lo vigila;
  - la ruta se **redacta en todos los registros** (acceso, errores y trazas), incluidas sus variantes: barra final,
    mayúsculas y codificación por porcentaje.
- **W3 se retira.** D-330 aprobó tres variantes de la página `/invite/<código>`, entre ellas «This invite has expired or
  was revoked» (W3). Pintarla exige que la página lea la base, y eso la convierte en un oráculo público sobre la ruta,
  que es justo lo que este diseño evita. Lo de «caducada o revocada» lo dice **la app**, a partir de `reason` en
  `/invitations/preview`, cuando el invitado pega el código. **Pendiente de que el owner lo confirme**: lo pregunta el
  orquestador.
- **El código va en la ruta de una URL**, contra el motivo de ADR-0011 («el token va en el cuerpo para que no acabe en
  logs»). Lo aceptó el owner en D-329. La severidad afinada está en «Riesgos aceptados», y la alternativa con fragmento
  (`#código`) queda como opción del owner.
- Las respuestas de error de `register` no revelan si el código existía. «El usuario ya existe» sí se dice, porque sólo
  puede verlo quien tiene un código válido.
- **Límites de tasa y túnel** (riesgo aceptado): en `preview`, `register` y `redeem` **no se descuentan del cupo por IP los
  intentos con código válido**. Así, un límite que el túnel vuelve global (§4) no impide registrarse a quien tiene un
  código real.

### 3. Reset de credencial por un admin

Las rutas son las de ADR-0011 §«Reset de credenciales»: `POST /api/v1/admin/users/{user_id}/credential-reset`
(`users.manage` y reautenticación reciente) y `POST /api/v1/auth/credential-reset/redeem` (público, respuesta genérica).

- **Tabla `credential_reset`:** `id`, `user_id` (FK `ON DELETE CASCADE`), `token_hash` (SHA-256, `UNIQUE`),
  `created_by_user_id` (FK `ON DELETE CASCADE`), `created_at`, `expires_at`, `used_at`, `revoked_at` y `link_base_url`
  (B5). El token tiene el mismo formato que el código de invitación (§2) y se devuelve **una sola vez**.
- **Caducidad: 24 h** por defecto, configurable. Es lo que dice la maqueta («It expires in 24 hours»), y un plazo más
  corto no da tiempo a entregarlo fuera de banda.
- **Un solo token vivo por usuario:** emitir uno nuevo revoca el anterior en la misma transacción.
- **Quién puede emitirlo:** sobre un Listener, `users.manage`; sobre un Admin, sólo el Owner (D-24); **sobre el Owner,
  nadie por la API**: es el break-glass por consola (D-328.5, ADR-0006). Nadie emite un reset sobre sí mismo (§8, B3).
  El objetivo tiene que estar `active`.
- **Canje (A3).** Un token emitido bajo un estado no puede canjearse bajo otro. En una transacción, con `FOR UPDATE` sobre
  el token, el objetivo y el emisor:
  1. vuelve a evaluar `canActOn(emisor, objetivo, credential_reset)` con los roles y estados **actuales**;
  2. exige que el emisor y el objetivo sigan `active`;
  3. exige que el objetivo **no** sea Owner;
  4. consume el token de forma atómica;
  5. aplica la política de contraseña de ADR-0006 §4;
  6. **revoca todas las sesiones** del usuario y, con ellas, sus familias de refresh (D-328.5, D-331.1);
  7. audita `users.credential_reset.redeemed` y escribe `credential_changed` en el diario (§6).

  Si falla cualquier comprobación, la respuesta es la genérica de token no válido. **No crea sesión:** el cliente lleva a
  la pantalla de login, igual que tras cualquier «olvidé la contraseña».
- **Revocación de resets pendientes (A3).** Cambiar el rol de un usuario, desactivarlo o traspasar la propiedad revoca,
  en la misma transacción, los resets pendientes **sobre** él y los que él **emitió**. Así se cierran los tres casos de
  la auditoría:
  - un Listener ascendido a Admin después de que un Admin emitiera su reset;
  - un Owner que traspasó la propiedad con resets de Admins pendientes;
  - un objetivo desactivado.
- **Las sesiones se cierran al canjear (D-331.1)**, no al crear. Cerrarlas al crear no protegería de nada, porque la
  contraseña antigua sigue valiendo hasta el canje. El texto de la maqueta de escritorio («Creating this link signs luis
  out of every device») se corrige.
- **Límite de tasa del canje (B7):** el de `register`, 5/h por IP, sin descontar los intentos con token válido (§2).
- **Purga (B7):** los resets terminales (usados, caducados o revocados) se borran a los 30 días con el mismo trabajo que
  las invitaciones.
- **`credential_state` no se crea aquí.** Su escritor es la reconciliación tras restaurar (M25, D-104). Cuando exista,
  el canje de un reset **es** la salida de `CREDENTIAL_RESET_REQUIRED` (ADR-0006 §«Reconciliación»): limpia el estado en
  la misma transacción. M25 lo añade al canje (B7).
- **Ruta pública nueva `GET /reset/{código}` (D-331.3)**, gemela de `/invite/{código}` y con las mismas reglas de §2 y
  B6: sin base, sin formulario, sin JavaScript, validación de forma y ruta redactada en todos los registros. El canje se
  hace en la app. Va a la lista cerrada con un límite de 30/min por IP.

### 4. URL pública del servidor (D-329 y su enmienda)

- **`MELORA_PUBLIC_URL` es opcional.** Si está, se valida al arrancar con las reglas de abajo. Si no es válida, el
  servidor no arranca.
- **Sin la variable, el servidor no deriva ninguna dirección de la petición.** Al crear una invitación o un reset, el
  cliente de quien los crea manda en el cuerpo la dirección base con la que está conectado (`client_base_url`, la que
  guardó al añadir el servidor). El servidor la usa para componer el enlace y la guarda en `link_base_url` (B5), para
  poder mostrarla en la lista de invitaciones y para auditoría.

  **Por qué basta, corregido (B5).** La primera versión decía que un valor manipulado «sólo engaña a quien lo
  manipuló». No es exacto: el enlace se reenvía al invitado, así que un actor autenticado con `invitations.manage`
  podría componer un enlace hacia otro sitio. Pero ese mismo actor ya puede mandarle al invitado cualquier enlace por
  el mismo canal; el servidor no le da ninguna capacidad nueva. Lo que el servidor sí debe impedir es que el valor
  rompa el enlace o la página. Por eso la validación es estricta:
  - sólo `http` o `https`;
  - sin userinfo, sin ruta (salvo `/`), sin consulta ni fragmento;
  - host acotado en longitud y sintaxis (nombre DNS, IPv4 o IPv6 entre corchetes) y puerto opcional;
  - `http` sólo para `localhost` o una IP privada **literal**, comprobado por sintaxis y sin resolver DNS (D-48);
  - longitud total acotada.

  `Host` y `X-Forwarded-*` no intervienen.
- **Con la variable, gana la variable** y el campo del cliente se ignora.
- **Las páginas `/invite/{código}` y `/reset/{código}`** muestran `MELORA_PUBLIC_URL` si está configurada. Si no,
  muestran el `Host` de la propia petición, validado con la sintaxis de arriba, escapado y sin almacenarse. Aquí no hay
  riesgo: se le enseña al navegador la dirección que él mismo usó. Si el `Host` no pasa la validación, la página dice
  «la dirección de este enlace» en lugar de repetirlo.
- **Relación con D-109 y M26:** son cosas distintas. La confianza en el proxy inverso decide qué IP de cliente se cree
  (límites de tasa y lista de sesiones), no la URL pública. El efecto del túnel sobre los límites está en «Riesgos
  aceptados».

### 5. La propia contraseña y el propio email

- **`POST /api/v1/me/password`** con `{ current_password, new_password }`.
  - La contraseña actual **es** la reautenticación (D-328.6). Se verifica con el coste de ADR-0006 §4 y, si es correcta,
    se sella `session.reauth_at`, así que §4 y §8 quedan cumplidas a la vez sin una llamada previa a `/auth/reauth`.
  - Después revoca **todas las demás** sesiones, conserva la actual, audita `users.password.changed` y escribe
    `credential_changed` en el diario.
  - El límite de intentos fallidos es el del login por cuenta, para que la ruta no sirva para adivinar contraseñas con
    una sesión robada.
- **`PATCH /api/v1/me/email`** con `{ current_password, email }`.
  - Igual que la contraseña: la actual es la reautenticación (maqueta 09b, «asks for password»).
  - **No** revoca sesiones: el email no es una credencial de acceso en v1.
  - Se audita como `{"field": "email", "changed": true}`, sin valores (ADR-0006 §13.1), y no va al diario.
  - Admite vaciarlo (D-331.4).
- **El email es opcional (D-331.4), no está verificado y no se usa para nada operativo.** El registro no lo pide. Es
  único cuando existe: el índice sobre `lower(email)` no choca con los nulos. Sin SMTP (D-06, D-75) no hay forma de
  comprobar que es de quien lo escribe. Por eso no sirve para iniciar sesión (el login es por `username`), no recupera la
  cuenta y no se le manda nada. Es un dato de contacto que ve el administrador, y la UI no lo presenta como verificado.
  El bootstrap del Owner sigue exigiendo `MELORA_OWNER_EMAIL`, sin cambios.
- **`PATCH /api/v1/me/profile`** para `display_name`: sin reautenticación, auditado como hecho, sin valores.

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

**El sujeto es siempre un digest**: el `subject_digest` guardado en `app_user` (§1, H1) para todos los tipos, nunca el
`user_id`. ADR-0004 decía «el `user_id` opaco» para los tipos que no son borrados, pero el diario es append-only y no
caduca: un `role_changed` con el `user_id` en claro seguiría enlazando a esa persona después de borrarla, y ninguna
seudonimización puede tocar el fichero. La reconciliación (M25) ya calcula digests de los usuarios restaurados para
§13.4, así que no le cuesta nada.

**Tipos de M24a.** Cada entrada lleva el estado completo y no la diferencia, para que reaplicar sea idempotente y gane
el más reciente por sujeto y dimensión (ADR-0004):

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
(`external_account_unlinked`) no entra:** su operación es de M21, pero quien la reaplica es M25, y se añade allí junto a
su lector, siguiendo D-105. Nunca hay en el diario contraseñas, hashes, tokens, emails ni usernames (D-88).

**Espejo en la base.**

- `tombstone_journal_entry` se generaliza en `security_journal_entry(generation PK, kind, subject_digest,
  digest_key_version, tombstone_id NULL → user_tombstone, payload jsonb, journaled_at NULL)`.
- El contador de fila única `deletion_generation` se llama `journal_generation` y vive en `security_journal_state`, junto
  a `instance_id`.
- Las dos tablas de §8.2 nunca llegaron a crearse (`0007:13-16`), así que no hay nada que migrar.
- Es un nombre nuevo, y m5b §2.3 pedía no inventar vocabulario. Se hace porque el nombre antiguo describe sólo uno de los
  ocho tipos.

**Escritor único.** Un módulo de plataforma (la especificación lo nombra) es el **único** que escribe en el fichero y
en el espejo. Hay una prueba de arquitectura que lo vigila. El protocolo es el de ADR-0004 §8.2, con dos cambios:

1. **Comprobación previa** de que el diario es escribible y de que `k_tombstone` está disponible. Qué pasa si falla
   depende del tipo de operación (B1):
   - **Las restrictivas siguen adelante**: desactivar, revocar sesiones, retirar concesiones, degradar un rol y cambiar
     una credencial (contraseña propia o canje de reset). Quedan con `journaled_at = NULL` y elevan una alarma de salud.
     Bloquearlas impediría contener un ataque justo cuando la instancia está en mal estado. Lo que se pierde, si además
     hubiera una restauración antes del anexado, es reaplicar esa restricción. Y la reconciliación ya revoca **todas**
     las sesiones (D-89).
   - **Las expansivas responden `503`** con un `code` estable y **no empiezan**: reactivar, ascender, conceder, traspasar
     la propiedad, emitir un reset y registrar por invitación.
   - **El borrado de usuario** sigue la regla literal de ADR-0004 §8.2: no empieza. Es irreversible y lo único que
     sobrevive a una restauración es su línea del diario. Para contener, se desactiva, que sí sigue adelante.
2. En la transacción de la operación: `journal_generation += 1`, fila espejo con `journaled_at = NULL`, y commit.
3. **Vaciado en orden (B2).** El escritor toma el bloqueo exclusivo del fichero y, **con el bloqueo puesto**, anexa
   **todas** las filas pendientes en orden de `generation`, no sólo la suya. Cada una se anexa con `O_APPEND` y `fsync`
   y se marca `journaled_at`. Dos `api` que hacen commit con las generaciones 7 y 8 y llegan al bloqueo al revés siguen
   escribiendo 7 antes que 8, porque quien entra primero vacía las dos. Una fila de una transacción todavía no confirmada
   tiene un hueco de generación por debajo, y el vaciado se detiene en él. Si la transacción aborta, el contador no
   avanza, así que el hueco no existe.
4. El mismo vaciado se ejecuta al arrancar y periódicamente. Mientras haya pendientes, se mantiene la alarma de salud.

Prueba de B2: dos escritores concurrentes con commits cruzados. El fichero tiene que acabar en orden de `generation`, sin
huecos ni duplicados, con la cadena `prev` válida.

**Checkpoint (D-90): se escribe desde M24a.** Tras cada vaciado se guardan `last_generation`, `last_sha256` y su MAC,
con una clave derivada del llavero, en el volumen `keyring`, que `api` monta en escritura (`docker-compose.yml:280`).
Es lo único que detecta un truncado del final; si se empezara a escribir más tarde, todo lo anterior quedaría sin
protección. **Su validación completa** (S1-S5 y la reconciliación) **es de M25.** M24a sólo añade al arranque la señal
S4: si el espejo dice que el diario existe y el fichero falta, es ilegible o es de otra instancia, el servidor falla
cerrado.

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
  la verdad está en la base. Una petición con sesión revocada recibe `SESSION_REVOKED` y, al reconectar, se relee
  `/me/bootstrap`.
- **El servidor cierra el stream de la sesión afectada (B4).** Al recibir `account.status_changed` o `session.revoked`,
  cada proceso `api` entrega el evento y **cierra de inmediato** los streams `/events` de las sesiones revocadas o del
  usuario desactivado. No se espera a la revalidación de 30 s (`event_stream.py:51,196-207`), que se queda como red de
  seguridad por si se pierde un aviso. Prueba: tras desactivar, el stream se cierra muy por debajo de esos 30 s.
- **ADR-0006 §3 y §5 se enmiendan:** la caché de sesiones con `NOTIFY` no se construye. La revocación ya es efectiva en
  la siguiente petición, porque todo se lee de la base, y el requisito de D-328.10 («al momento, como Jellyfin») lo
  cumplen el aviso y el cierre del stream.
- **Defensa en profundidad:** el servidor rechaza igualmente cualquier acción que el cliente siga ofreciendo (D-05).

### 8. Reglas de objetivo y traspaso de Owner

**Reglas que `canActOn` añade a ADR-0006 §2 (B3):**

- **Nadie es objetivo de sí mismo** en una acción administrativa: un actor no cambia su propio rol, ni se desactiva, ni
  se borra, ni se emite un reset, ni toca sus propias concesiones. Lo propio va por `/me/*` (§5).
- **El rol `owner` sólo cambia por `owner.transfer`.** El cambio de rol admite sólo `listener ↔ admin`. Ninguna ruta de
  cambio de rol puede degradar al Owner ni ascender a nadie a Owner, así que la instancia no puede quedarse sin Owner por
  esa vía. El índice único (abajo) impide además que haya dos.
- **Las concesiones son un conjunto cerrado** declarado en código (hoy, los permisos retirables de D-35, como
  `downloads.request`). Un Admin sólo concede o retira las que él mismo tiene.
- El Owner no se puede borrar ni desactivar (D-328.4). Un Admin no actúa sobre otro Admin ni sobre el Owner (ADR-0006
  §2).
- **Pruebas negativas**, una por regla, con el motivo estable de la denegación.

**Traspaso de Owner:**

- Exclusivo del Owner, con reautenticación reciente. La contraseña en el diálogo «Make owner» sella `reauth_at`, igual
  que en §5 (D-328.4). El destino tiene que ser **Admin y `active`**, y distinto del actor.
- **Una transacción**, en este orden:
  1. `FOR UPDATE` sobre las dos filas, en orden de `id` para no interbloquear;
  2. degradar al Owner actual a `admin`;
  3. promover al destino a `owner`;
  4. incrementar `permissions_version` de ambos;
  5. revocar las sesiones del **nuevo** Owner (ADR-0006 §2);
  6. revocar los resets pendientes y las invitaciones de Admin que emitió el saliente (A3, A4);
  7. escribir `owner.transfer` en la auditoría y `owner_transferred` en el diario;
  8. `pg_notify`.
- **El orden degradar-y-promover es obligatorio.** El índice único real (`0003`) es incondicional sobre `status`, no
  `WHERE … AND status = 'active'` como dice ADR-0006 §2: «como máximo un Owner, activo o no»
  (`user_deletion.py:82-91`). Promover primero viola el índice. ADR-0006 §2 se enmienda para describir el índice tal
  como está.

### 9. Avatar

- **No es artwork de la pool.** La pool es compartida y sobrevive al borrado del usuario (D-24). El avatar es
  `UserPrivateState` y muere con él.
- **Almacén:** el mismo volumen de carátulas (`/data/artwork`, que `api` monta en escritura), en un subárbol propio,
  `avatars/`, ajeno a la tabla `artwork`. Se descarta un volumen nuevo porque añadiría despliegue sin necesidad. Medido
  por la auditoría: la ruta de carátulas no puede servir `avatars/` (`media_artwork.py:154`, `artwork_files.py:47-62`).
  **No se usa el directorio temporal de carátulas** (B8): la escritura atómica usa un temporal propio dentro de
  `avatars/`.
- **Tabla `user_avatar`:** `user_id` PK y FK, `file_key` aleatorio (nunca el `user_id`), `content_type`, `width`,
  `height`, `bytes` y `updated_at`.
  - Entra en `USER_SCOPED_TABLES`.
  - `file_key` se valida con su alfabeto y su longitud antes de construir cualquier ruta (B8).
  - El fichero se borra **después** del commit, y un barrido periódico borra los huérfanos.
- **Validación (B8):**
  - subida de hasta **2 MB** (lo dice el prototipo, «PNG or JPG, up to 2 MB»), con el límite aplicado al leer el cuerpo
    y no después;
  - tipo detectado por el contenido, no por la cabecera. Sólo PNG y JPEG, y **un solo fotograma**;
  - el número de píxeles se comprueba **con las dimensiones de la cabecera, antes de `load()`**, para evitar bombas de
    descompresión;
  - la decodificación va bajo el semáforo `image_cpu` de las carátulas, con Pillow (ADR-0029, sin dependencia nueva);
  - `exif_transpose`, recorte a cuadrado, reescalado a 512 px y **recodificación**. Así se eliminan los metadatos (EXIF
    con GPS) y cualquier carga escondida.
- **Lectura:** `GET` autenticado del avatar propio, y de otros usuarios con `users.read`. Lleva `X-Content-Type-Options:
  nosniff` y `Cache-Control: private`. El `404` es indistinguible del `403`: quien no puede ver un avatar no sabe si
  existe (B8). No es material de reproducción, así que no lleva ticket (ADR-0006 §9).

### 10. Migraciones y privilegios

A partir de `0055`, una pieza por migración. Cada función nueva lleva **`SET search_path = pg_catalog, pg_temp`** con
objetos calificados (A1, `0008:69-71`) y `REVOKE … FROM PUBLIC`.

| Migración | Contenido | GRANT a `melora_app` | GRANT a `melora_worker` |
|---|---|---|---|
| `0055` | `invitation` y `credential_reset` | `S/I/U/D` en ambas | `S` y `DELETE` en ambas (purga de 30 días) |
| `0056` | `app_user.email` nullable (D-331.4); `app_user.subject_digest` y `digest_key_version` con índice único y disparador de inmutabilidad (H1) | sin cambios | — |
| `0057` | `security_journal_state` (fila única) y `security_journal_entry` | `S/I/U` (`U` sólo para `journaled_at` y el contador) | ninguno |
| `0058` | `delete_user_account(...)` `SECURITY DEFINER`; `REVOKE TEMPORARY … FROM PUBLIC` si ninguna pieza lo necesita (A1) | `EXECUTE` | ninguno |
| `0059` | `DELETE` de `melora_app` en las seis tablas de §1 e `I/D` en `user_permission_grant` | según §1 | — |
| `0060` | `user_avatar` | `S/I/U/D` | ninguno |

- Las acciones de auditoría nuevas se declaran como **tupla literal** con el nombre que busca la prueba de arquitectura:
  - usuarios: `users.disable`, `users.enable`, `users.role.change`, `users.permissions.change`;
  - cuenta propia: `users.password.changed`, `users.email.changed`, `users.profile.changed`;
  - reset: `users.credential_reset.issued`, `users.credential_reset.redeemed`;
  - invitaciones: `invitations.create`, `invitations.revoke`, `invitations.redeem`;
  - propiedad: `owner.transfer`.
- Las tablas nuevas que referencian `app_user` entran en el `TRUNCATE` de `tests/integration/test_owner_bootstrap.py`.
- Las piezas que añaden migración ejecutan la batería de integración completa (`.claude/rules/server.md`).

## Rationale

- **§1** es la forma más pequeña de dar a la API el borrado sin devolver el privilegio cuyo abuso se demostró en M5b. Lo
  peligroso —tombstone y seudonimización— queda en la base, atado al borrado de la fila, con objetos calificados y con
  un digest que la aplicación ya no elige al borrar. Lo que no es peligroso —borrar datos propios del usuario— se queda
  donde ya vive el registro de tablas y su prueba de deriva.
- **§2 y §3** concretan en tablas lo que ADR-0006 y ADR-0011 ya decidieron. Atan cada código a la autoridad **actual**
  de quien lo emitió, y la única superficie nueva (las dos páginas HTML) se diseña para no saber nada de la base.
- **§4** elimina el problema de las cabeceras en lugar de mitigarlo, y valida lo que aporta el cliente como dato no
  confiable.
- **§6** fija el formato una sola vez y antes de que exista una sola línea, que es lo que D-105 pedía por ser
  append-only. Unificar el contador hace la detección de restauraciones más fuerte sin coste. Dejar pasar las
  operaciones restrictivas con el diario caído prioriza contener sobre registrar, que es el orden correcto en un
  incidente.
- **§7** usa el canal que ya existe y no construye una caché que el código ya no necesita.

## Consequences

**Positivas**

- La CLI y la API borran con el mismo código y las mismas garantías.
- El diario nace completo (escritor, espejo, encadenado, vaciado ordenado y checkpoint), y M25 sólo tiene que leerlo.
- Ninguna ruta pública nueva sirve para enumerar códigos o cuentas.
- Una invitación o un reset nunca valen más que la autoridad actual de quien los emitió.

**Negativas**

- La corrección del digest se confía a la aplicación una vez, al crear el usuario (H1). Un digest mal calculado en ese
  momento no se detecta hasta la reconciliación.
- Escribir el checkpoint en el volumen del llavero amplía lo que `api` escribe allí, que hasta ahora era sólo la clave
  generada en el primer arranque.
- Con el volumen `instance` roto, las operaciones expansivas y el borrado responden `503`. Las restrictivas siguen, pero
  sin línea en el diario hasta que se repare (B1).
- Entre el commit y el anexado queda la ventana residual de ADR-0004 §8.2, ahora para los ocho tipos.
- El relleno del digest de las cuentas existentes añade un paso a la preparación de `api`.

## Riesgos aceptados, con la severidad afinada

| Riesgo | Severidad | Por qué se acepta | Mitigación |
|---|---|---|---|
| **El código de reset va en la ruta** (`/reset/{código}`) | **Media-alta** | Quien lo intercepte se queda con una cuenta **existente**, que puede ser de Admin, durante 24 h: le basta canjearlo antes que el legítimo. Lo verán el proxy (Cloudflare), el historial del navegador y cualquier vista previa de enlaces del canal de mensajería | Un solo uso, 24 h, revocación al emitir otro (§3), comprobación de la autoridad actual al canjear (A3), canje auditado, ruta redactada en los registros de Melora, y el canje revoca todas las sesiones, así que el legítimo nota que lo han echado. La alternativa con fragmento es una opción del owner (abajo) |
| **El código de invitación va en la ruta** (`/invite/{código}`) | **Baja-media** | **No es simétrico con el reset:** quien la intercepte crea una cuenta **nueva** con el rol ofrecido. No toma ninguna cuenta existente, y el invitado legítimo se entera porque el código ya no le vale | Un solo uso, 7 días, revocable, emisor revalidado (A4), y el alta es visible y auditada |
| **Detrás del túnel sin M26, el límite por IP es global** | Baja (denegación de servicio, no fuerza bruta) | Con 128 bits por código, la fuerza bruta no es viable con ningún límite. Lo que se pierde es que un tercero agote el cupo compartido | Los intentos con código válido no descuentan del cupo (§2). Revisar al cerrar M26 (D-109) |
| **Un Admin puede tomar la cuenta de un Listener mediante un reset** | Baja | Es inherente a `users.manage`: quien gestiona cuentas puede restablecerlas, igual que en Jellyfin o Navidrome | Reautenticación al emitir, auditoría de emisión y de canje, y el Listener pierde sus sesiones al canjear, así que lo nota |

**La alternativa del fragmento, para que decida el owner (no se decide aquí).** El enlace sería `…/invite#CÓDIGO` y
`…/reset#CÓDIGO`. Un navegador **no envía** el fragmento al servidor ni a ningún proxy, así que el código no aparecería
en los registros de Cloudflare ni en los de Melora. Tiene dos costes:

- la página, que hoy no tiene JavaScript (D-330), no puede leer el fragmento. Habría que añadir un script mínimo con su
  hash en la CSP, o bien que la página diga «el código es lo que va detrás de `#` en la dirección»;
- no protege del historial del navegador ni de las vistas previas del canal de mensajería, que ven la URL entera.

Puede aplicarse sólo al reset, que es el de mayor severidad.

## Preguntas para el owner

Resueltas en D-331: P-1 (sesiones al canjear), P-2 (26 caracteres), P-3 (`/reset` gemela de `/invite`) y P-4 (email
opcional y único cuando existe). Quedan:

- **W3:** se retira la página «This invite has expired or was revoked», aprobada en D-330, y ese mensaje lo da la app con
  `/invitations/preview` (§2). La pregunta la hace el orquestador.
- **Fragmento:** ¿el código va en la ruta (aceptado en D-329) o en el fragmento `#`, para el reset, para los dos o para
  ninguno? Ver «Riesgos aceptados».

## Validation / revisit trigger

- Las pruebas de §1, incluidos el ataque I1 por la función y el de la tabla temporal sombra, en rojo al quitar la
  protección y en verde con ella.
- La comprobación del `users.delete` de la misma transacción, probada con y sin savepoint.
- Las pruebas de A3 y A4: un reset o una invitación emitidos antes de un cambio de rol, una desactivación o un traspaso
  no valen después.
- El conjunto exacto de rutas públicas contiene las cinco nuevas y nada más.
- El vaciado del diario con dos escritores concurrentes deja el fichero en orden.
- Revisar §4 y los límites por IP al cerrar M26 (D-109).
- Revisar §6 si M25, al implementar la lectura, encuentra que algún `payload` no basta para reaplicar.
