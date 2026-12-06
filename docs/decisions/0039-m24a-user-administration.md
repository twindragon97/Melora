# ADR-0039: Administración de usuarios, invitaciones, reset de credencial y diario de seguridad (M24a)

- Status: Accepted (D-333, 2026-11-06). Enmienda ADR-0004 (el sujeto del diario es sólo el digest y el formato queda unificado), ADR-0006 §2/§3/§5 (la regla real de Owner único, sin caché de sesiones y con aviso inmediato) y ADR-0011 §6 (código en la ruta sólo para las invitaciones).
- Date: 2026-11-06
- Enmienda: ADR-0004 §8.2 (formato y espejo del diario), ADR-0006 §2 (índice de Owner tal como está; reglas sobre uno
  mismo), §3 y §5 (la caché con `NOTIFY` no se construye), §7 (formato del código), ADR-0009 §7 (tres eventos de cuenta
  se entregan efímeros), ADR-0011 §6 (dos páginas HTML públicas nuevas y un campo más en la previsualización). Lo que no
  se menciona sigue vigente.
- Origen: D-327, D-328, D-329 (con su enmienda), D-330, D-331, D-332; D-24, D-35, D-88, D-90, D-92, D-104, D-105, D-109.
  Estado medido: `docs/discovery/m24a-technical-state.md`. Preguntas: `docs/discovery/m24a-inventory.md` §4.
  Maquetas 1:1: `docs/design/m24a-mobile.html`, `docs/design/m24a-desktop.html`.
- Revisiones del 2026-11-06:
  - incorpora la auditoría de diseño `docs/quality/m24a-review-audit.md` (A1-A4, H1, B1-B8) y las respuestas de D-331
    (P-1 a P-4);
  - incorpora D-332: W3 retirada y código del reset en el fragmento;
  - incorpora la re-auditoría del mismo documento (N1-N5).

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
   - **el actor `system` sólo se admite si `session_user` es el rol de consola, `melora_owner` (N1).** Con cualquier
     otro llamante, la entrada tiene que llevar `actor_kind = 'user'`. Es una lista de permitidos, no de excluidos: un
     rol nuevo que reciba `EXECUTE` en el futuro no hereda la excepción;
4. **lee el digest guardado en `app_user`** (`subject_digest`, `digest_key_version`; ver H1 más abajo), no uno que le
   pase la aplicación;
5. **inserta el tombstone y falla si ya existe** uno con ese `subject_digest` (H1). En el borrado normal no puede existir:
   el digest es único entre usuarios vivos y no puede coincidir con un tombstone (abajo). El caso de ADR-0006 §13.3 de
   «usuario resucitado y borrado otra vez», que reutiliza el tombstone, sólo se da tras restaurar y lo resuelve la
   reconciliación de M25 por su propio camino, no esta función. El seudónimo candidato lo genera la aplicación;
6. seudonimiza la auditoría del objetivo (ADR-0006 §13.3, pasos 2-4);
7. borra la fila de `public.app_user`;
8. incrementa el contador del diario e inserta la fila espejo (§6). El contador se bloquea en último lugar (N5);
9. devuelve el seudónimo, la generación y los recuentos de filas seudonimizadas.

**La propiedad que importa, y por qué la función no reabre I1:** la seudonimización y el borrado de la fila del usuario
ocurren en la misma llamada y sobre objetos calificados. Si el `DELETE` de `app_user` falla —por ejemplo porque queda
estado privado que lo referencia—, la llamada entera falla y no queda ningún usuario vivo seudonimizado. `melora_app`
sigue **sin** poder insertar tombstones ni hacer el `UPDATE` de seudonimización por su cuenta.

*Medido en M24a-5 S1b (2026-11-08):* el ejemplo del «estado privado que lo referencia» no se da hoy. La única clave
foránea `RESTRICT` hacia `app_user` es la de `audit_event`, que el paso 6 deja a `NULL`; las tablas de usuario
(playlists, likes, historial…) van en cascada, así que el `DELETE` del paso 7 se las lleva. La atomicidad se probó
forzando el fallo del paso 7 con un disparador temporal. El borrado por `USER_SCOPED_TABLES` en Python sigue siendo el
camino explícito; la cascada no es una barrera.

**H1: el digest vive en `app_user` y no se recibe como parámetro.** Si la función confiara en el `subject_digest` que le
llega, la aplicación (o quien la controle) podría plantar el tombstone de un usuario vivo con el digest de otro, o
mezclar a dos usuarios. Por eso:

- `app_user` gana `subject_digest` y `digest_key_version`. La aplicación los calcula al **crear** el usuario (registro
  por invitación, `create-user`, bootstrap del Owner), porque `k_tombstone` vive en el llavero y no en la base.
- Hay un índice único sobre `subject_digest`.
- Un disparador de inmutabilidad completo (N3), en una función `SECURITY DEFINER` con el mismo `search_path` que la de
  borrado:
  - en todo `INSERT` nuevo de `app_user`, **exige** `subject_digest` y `digest_key_version` no nulos;
  - rechaza el paso de valor a `NULL` y cualquier cambio de un valor ya escrito, **incluida** la `digest_key_version`;
  - el único `UPDATE` admitido es `NULL → valor`, y sólo con las dos columnas a la vez. Es el relleno de las cuentas
    previas a la migración;
  - tanto en `INSERT` como en `NULL → valor`, rechaza un digest que ya exista en `user_tombstone`.
- Las cuentas que ya existen se rellenan en la fase de preparación de `api`, antes de servir tráfico, porque una
  migración no tiene la clave. El relleno es **idempotente** (N3): sólo toca filas con digest nulo, calcula el mismo
  valor para el mismo `user_id` y versión, y repetirlo, o que lo ejecuten dos `api` a la vez, no cambia nada ni falla.
  La función de borrado **falla** sobre un usuario sin digest.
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
- Llamarla sin la entrada `users.delete`, con la entrada de otra transacción o con otro objetivo falla. Con la entrada
  escrita dentro de un savepoint, funciona.
- Con actor `system`, la función sólo funciona si llama `melora_owner`. Desde `melora_app` y desde un rol de prueba con
  `EXECUTE` falla (N1).
- Llamarla sobre el único Owner, sobre un usuario sin digest o con un tombstone ya existente falla.
- Disparador del digest (N3): falla cambiar el digest, ponerlo a `NULL`, cambiar sólo la versión, insertar un usuario
  sin digest y rellenar con un digest que ya tiene tombstone. Dos rellenos concurrentes no fallan y dejan el mismo
  valor.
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
| `failed_attempts` | registros fallidos con este código (N2) |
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
  - `register`, bajo `FOR UPDATE` sobre el emisor y la invitación (orden de N5), exige que el emisor siga `active`, que
    conserve `invitations.manage` y que su rol **actual** cubra `offered_role` (una invitación de Admin requiere que el
    emisor siga siendo Owner);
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
| `POST /api/v1/invitations/preview` | Código en el cuerpo. Devuelve `{ valid, server_name, offered_role, inviter_display_name, reason }`. Los tres del medio sólo si `valid`; `reason` lo explica abajo. Búsqueda por hash, y el emisor se revalida (N4) | 10/min por IP (ADR-0011) |
| `POST /api/v1/auth/register` | Código, `username`, contraseña y datos del dispositivo. Primero comprueba el código, **antes** de calcular Argon2 (N2). Bajo `FOR UPDATE`, comprueba al emisor (A4), consume la invitación con el `UPDATE … WHERE uses < max_uses AND revoked_at IS NULL AND expires_at > now()` y crea el usuario con `offered_role` y su digest (§1) **en la misma transacción**. Responde lo mismo que `/auth/login` (crea sesión). Ante un código inválido, el error es genérico | 5/h por IP (ADR-0011) |
| `GET /invite/{código}` | Página HTML mínima de D-329, sin formulario y sin JavaScript (`m24a-desktop.html:244`) | 30/min por IP |

- `inviter_display_name` es **nuevo** respecto a ADR-0011 §6: la pantalla aprobada dice «joel invited you». Sólo lo ve
  quien tiene un código válido.
- **Qué dice `/invitations/preview` de un código que no vale.**
  - Con un código que **no existe**, la respuesta es `valid: false` sin motivo, la misma que cualquier código inventado,
    así que no hay oráculo.
  - Con un código que existe pero está **caducado, revocado o usado**, devuelve `reason: "expired" | "revoked" | "used"`.
    Esto no añade enumeración: para recibir el motivo hay que tener un código real de 128 bits. Es lo que permite a la
    app decir «This invite has expired or was revoked» (W3, abajo).
  - **Emisor revalidado (N4).** `preview` aplica las mismas comprobaciones de A4 que `register`, sin bloquear: si el
    emisor ya no está activo o su rol actual no cubre el ofrecido, responde `valid: false` con `reason: "revoked"`. Así
    la app no anuncia una invitación que el registro va a rechazar.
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
- **W3 queda retirada (D-332.1).** D-330 había aprobado la variante «This invite has expired or was revoked» de la
  página `/invite/<código>`. Pintarla exigiría que la página leyera la base, y eso la convertiría en un oráculo público
  sobre la ruta. Lo de «caducada, revocada o usada» lo dice **la app** al pegar el código, con `reason` de
  `/invitations/preview`. Las dos variantes restantes de D-330 siguen en pie.
- **El código de invitación va en la ruta de una URL**, contra el motivo de ADR-0011 («el token va en el cuerpo para que
  no acabe en logs»). Lo aceptaron el owner en D-329 y D-332.2 porque la invitación sólo crea una cuenta **nueva**. La
  severidad está en «Riesgos aceptados». El reset, que sí da acceso a una cuenta existente, va en el fragmento (§3).
- Las respuestas de error de `register` no revelan si el código existía. «El usuario ya existe» sí se dice, porque sólo
  puede verlo quien tiene un código válido, y el tope de fallos por código (abajo) lo acota.
- **Límites de tasa (N2, que corrige a B-túnel).** La versión anterior eximía del cupo por IP **todo** intento con un
  código válido. Eso dejaba a quien tuviera un código real enumerar usuarios en `register` y gastar CPU con Argon2 sin
  límite. Ahora:
  - **sólo se exime** del cupo por IP un intento con un código **canjeable ahora**: existe, no está caducado, revocado
    ni usado, y el emisor pasa A4. Un código caducado o revocado cuenta como cualquier otro;
  - **el código se comprueba antes de Argon2**, y la política de contraseña (longitud y lista de denegación) también.
    Un intento que va a fallar por eso no cuesta un hash;
  - **tope de fallos por código:** cada registro fallido con un código canjeable (usuario ya existente o contraseña
    rechazada) incrementa `failed_attempts`. Al llegar al tope (propuesto: 10, configurable), la invitación se revoca
    sola y se audita como `invitations.revoke` con actor `system`. Quien la emitió puede crear otra.

### 3. Reset de credencial por un admin

Las rutas son las de ADR-0011 §«Reset de credenciales»: `POST /api/v1/admin/users/{user_id}/credential-reset`
(`users.manage` y reautenticación reciente) y `POST /api/v1/auth/credential-reset/redeem` (público, respuesta genérica).

- **Tabla `credential_reset`:** `id`, `user_id` (FK `ON DELETE CASCADE`), `token_hash` (SHA-256, `UNIQUE`),
  `created_by_user_id` (FK `ON DELETE CASCADE`), `created_at`, `expires_at`, `used_at`, `revoked_at`, `failed_attempts`
  (N2) y `link_base_url` (B5). El token tiene el mismo formato que el código de invitación (§2) y se devuelve **una sola
  vez**.
- **Caducidad: 24 h** por defecto, configurable. Es lo que dice la maqueta («It expires in 24 hours»), y un plazo más
  corto no da tiempo a entregarlo fuera de banda.
- **Un solo token vivo por usuario:** emitir uno nuevo revoca el anterior en la misma transacción.
- **Quién puede emitirlo:** sobre un Listener, `users.manage`; sobre un Admin, sólo el Owner (D-24); **sobre el Owner,
  nadie por la API**: es el break-glass por consola (D-328.5, ADR-0006). Nadie emite un reset sobre sí mismo (§8, B3).
  El objetivo tiene que estar `active`.
- **Canje (A3, N5).** Un token emitido bajo un estado no puede canjearse bajo otro. El canje va en dos fases, para que
  Argon2 no se calcule con bloqueos tomados:
  1. **Fuera de la transacción:** se comprueba el token por hash (existe y es canjeable) y la política de la contraseña
     nueva. Si algo falla, respuesta genérica sin calcular Argon2 (N2). Después se calcula el hash Argon2 de la
     contraseña nueva.
  2. **En una transacción**, con el orden de bloqueo de N5 (§6): `FOR UPDATE` sobre las filas de `app_user` del objetivo
     y del emisor, en orden de `id`; después la fila del token; el contador del diario, el último. Con eso tomado:
     - vuelve a evaluar `canActOn(emisor, objetivo, credential_reset)` con los roles y estados **actuales**;
     - exige que el emisor y el objetivo sigan `active`, que el emisor **conserve `users.manage`** (N5) y que el
       objetivo **no** sea Owner;
     - consume el token de forma atómica y guarda el hash calculado en la fase 1;
     - **revoca todas las sesiones** del usuario y, con ellas, sus familias de refresh (D-328.5, D-331.1);
     - audita `users.credential_reset.redeemed` y escribe `credential_changed` en el diario (§6).

  Si falla cualquier comprobación, la respuesta es la genérica de token no válido, y el hash calculado se descarta.
  **No crea sesión:** el cliente lleva a la pantalla de login, igual que tras cualquier «olvidé la contraseña».
- **Revocación de resets pendientes (A3).** Cambiar el rol de un usuario, desactivarlo o traspasar la propiedad revoca,
  en la misma transacción, los resets pendientes **sobre** él y los que él **emitió**. Así se cierran los tres casos de
  la auditoría:
  - un Listener ascendido a Admin después de que un Admin emitiera su reset;
  - un Owner que traspasó la propiedad con resets de Admins pendientes;
  - un objetivo desactivado.
- **Las sesiones se cierran al canjear (D-331.1)**, no al crear. Cerrarlas al crear no protegería de nada, porque la
  contraseña antigua sigue valiendo hasta el canje. El texto de la maqueta de escritorio («Creating this link signs luis
  out of every device») se corrige.
- **Límite de tasa del canje (B7, N2):** 5/h por IP, igual que `register`. Sólo se eximen los intentos con un token
  canjeable ahora. Un intento con token canjeable que falla incrementa `failed_attempts`, y al llegar al tope (propuesto:
  10) el token se revoca solo.
- **Purga (B7):** los resets terminales (usados, caducados o revocados) se borran a los 30 días con el mismo trabajo que
  las invitaciones.
- **`credential_state` no se crea aquí.** Su escritor es la reconciliación tras restaurar (M25, D-104). Cuando exista,
  el canje de un reset **es** la salida de `CREDENTIAL_RESET_REQUIRED` (ADR-0006 §«Reconciliación»): limpia el estado en
  la misma transacción. M25 lo añade al canje (B7).

**Enlace y página del reset: el código va en el fragmento (D-332.2).**

- **Forma del enlace:** `<base>/reset#<código>`. El navegador **no envía** el fragmento al servidor, al túnel de
  Cloudflare ni a ningún proxy, y tampoco lo pone en la cabecera `Referer`. El código no llega a ningún registro de
  servidor.
- **Ruta pública `GET /reset`**, gemela de `/invite/{código}` (D-331.3): sin formulario, sin base y con el canje en la
  app. Va a la lista cerrada con 30/min por IP. **No existe `/reset/{algo}`:** cualquier ruta bajo `/reset/` responde el
  `404` genérico y se redacta en todos los registros, por si alguien pega el código en la ruta a mano.
- **Script en línea fijado por hash.** La página lleva un único `<script>` en línea, y la CSP lo autoriza con
  `script-src 'sha256-<hash>'`. No se permite `'unsafe-inline'` ni ningún otro origen. El resto de cabeceras es el de
  `/invite` (`no-store`, `no-referrer`, `nosniff` y `frame-ancestors 'none'`). El script:
  - lee `location.hash` y lo normaliza como en §2;
  - si no cumple el alfabeto y la longitud, muestra la variante genérica y no repite nada;
  - si los cumple, lo escribe con `textContent` (nunca `innerHTML`) en el bloque del código para copiar;
  - después borra el fragmento de la barra de direcciones y del historial de esa entrada con
    `history.replaceState(null, '', '/reset')`;
  - no hace ninguna petición de red.

  Una prueba fija el hash: si el script cambia y la CSP no, la prueba falla. Otra prueba comprueba que la respuesta no
  contiene ningún otro script.
- **Sin JavaScript (propuesta propia).** Un bloque `<noscript>` muestra los pasos —instalar la app, añadir el servidor e
  ir a «Reset password»— y explica que **el código es el texto que va detrás de `#` en este enlace**. No dice sólo «abre
  este enlace en un navegador con JavaScript», que dejaría al usuario sin salida si no tiene otro. Para que eso sea fácil
  de verdad, **el campo de canje de la app acepta el código suelto o el enlace entero**, y extrae lo que va detrás de
  `#`. Así, pegar el enlace completo funciona sin pasar por la página.
- **Lo que el fragmento no cubre:** el código sigue viajando en el mensaje que el admin manda por el canal que elija. Ese
  canal, y sus vistas previas de enlaces, ven la URL entera. Es inherente a entregar algo fuera de banda (ver «Riesgos
  aceptados»).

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
- **Las páginas `/invite/{código}` y `/reset`** muestran `MELORA_PUBLIC_URL` si está configurada. Si no, muestran el
  `Host` de la propia petición, validado con la sintaxis de arriba, escapado y sin almacenarse. Aquí no hay riesgo: se le
  enseña al navegador la dirección que él mismo usó. Si el `Host` no pasa la validación, la página dice «la dirección de
  este enlace» en lugar de repetirlo.
- **Relación con D-109 y M26:** son cosas distintas. La confianza en el proxy inverso decide qué IP de cliente se cree
  (límites de tasa y lista de sesiones), no la URL pública. El efecto del túnel sobre los límites está en «Riesgos
  aceptados».

### 5. La propia contraseña y el propio email

- **`POST /api/v1/me/password`** con `{ current_password, new_password }`.
  - La contraseña actual **es** la reautenticación (D-328.6). Se verifica con el coste de ADR-0006 §4 y, si es correcta,
    se sella `session.reauth_at`, así que §4 y §8 quedan cumplidas a la vez sin una llamada previa a `/auth/reauth`.
  - La verificación de la actual y el hash de la nueva se calculan **fuera** de la transacción que toma los bloqueos (N5).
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

> **ENMENDADA el 2026-11-25 por ADR-0044 decisión 9 (M25 P9). Esta sección tiene ahora UNA excepción enumerada, y
> leerla sin esto es leer un invariante falso.** El «todo nace en el espejo y llega al fichero por `flush`» ya no es
> universal: las líneas **`tombstones_overridden`** y el **`user_disabled`** que la acompaña **nacen en el fichero**,
> bajo el cerrojo exclusivo, y llegan al espejo por la reproducción del paso 8.
>
> **No es una preferencia: por el espejo no se puede, y está medido.** Con una base restaurada el contador va por
> detrás de la cola del fichero, así que esas líneas ocuparían una generación que el fichero ya tiene con otro
> contenido, y el vaciado falla con las dos políticas. El detalle y los números están en ADR-0044 decisión 9.
>
> La excepción está **acotada por mecanismo**, no por convención: `stage` falla cerrado para ese tipo y una prueba de
> arquitectura fija quién puede llamar a las dos funciones que escriben el fichero.
>
> **AMPLIADA el 2026-11-26: hay además una RECONSTRUCCIÓN, y no es lo mismo.** `melora journal rebuild-from-db`
> (ADR-0004 §8.7) **reescribe el fichero entero desde el espejo** cuando se pierde el volumen de instancia. Eso **no
> es una línea naciendo en el fichero**: no crea ninguna línea nueva, las **recompone byte a byte** desde las filas
> del espejo, que sigue siendo la autoridad. O sea que **no debilita este invariante: lo usa.**
>
> Y es demostrable, no un acto de fe: el **punto de control sobrevive** a ese escenario —vive en el volumen `keyring`,
> no en el de instancia (`platform/config.security_journal_checkpoint_directory`)—, así que la reconstrucción se
> **verifica** contra él y **falla cerrado** si no cuadra.

> **Requisito para M25, añadido el 2026-11-06 tras la re-auditoría de M24a-1a (R-1, R-2 y R-3).** Hoy las filas del
> espejo sólo están protegidas por los permisos de columna y por 0057, donde el contador sólo sube. Antes de que un
> lector de reconciliación **actúe** sobre el diario, una migración tiene que:
> - exigir que el contador suba exactamente `+1`;
> - exigir en `INSERT` que `generation = journal_generation` y `journaled_at IS NULL`;
> - restringir el `UPDATE` a `journaled_at` NULL → valor.
>
> El lector tiene que validar la cola contra el checkpoint firmado. Detalle en `docs/improvements.md` §48.1.

**El medio no cambia.** La copia autoritativa es `/data/instance/journal.jsonl` (ADR-0004 §8.2, así implementado en M24a-1a S4:
`config.security_journal_directory()`; el checkpoint, en `/keyring/journal.checkpoint`), en el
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

> **Enmienda (M25 P4, 2026-11-21): la frase de arriba NO describe lo implementado, y la tabla de abajo tampoco en dos
> filas.** Esta sección pedía en su lista de revisiones *«revisar §6 si M25, al implementar la lectura, encuentra que
> algún `payload` no basta para reaplicar»*. Encontrados **dos**. El primero, `credential_changed`, ya estaba
> anotado en la especificación de M25 y no es un defecto: D-88 prohíbe hashes en el diario, así que su única
> reaplicación segura es exigir un cambio de credencial. El segundo sí corrige esta sección:
>
> | `kind` | lo que esta tabla dice | lo que el código **escribe**, medido |
> |---|---|---|
> | `role_changed` | `{"role": …}` | `{"from": …, "to": …}` (`user_access_change.py`). **Sirve igual**: `to` es el estado completo. Sólo cambia la forma |
> | `permissions_changed` | `{"revoked": […]}`, «el conjunto completo tras el cambio» | `{"revoked": […], "restored": […]}` con `to_revoke = revoked - current` y `to_restore = current - revoked`, o sea **la DIFERENCIA de esa operación**. El conjunto completo (`revoked`) existe en la función y **no es** lo que se escribe |
>
> **Consecuencia, y es de diseño, no de redacción:** para `permissions_changed` **no se puede** «ganar el más
> reciente por sujeto y dimensión». Una sola entrada no determina el estado. Lo que sí funciona es aplicar **todas
> las entradas con `generation > journal_generation` de la base restaurada, en orden de generación**: el volcado ya
> refleja el estado hasta `journal_generation` (el contador y la fila se confirman en la misma transacción), y las
> posteriores son exactamente las que falta aplicar. Sigue siendo idempotente, porque «retira este conjunto y
> restituye ese otro» es una operación de conjuntos.
>
> Esa regla —**generación posterior al contador, en orden**— es además correcta para los otros cuatro tipos, así que
> la reaplicación de M25 usa una sola regla y no una por dimensión. **No se cambia el formato de escritura**: cambiar
> el `payload` ahora invalidaría los diarios ya escritos, y la regla de orden no lo necesita.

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

**Orden de bloqueo en toda operación de seguridad (N5).** El contador de fila única serializa todas las operaciones de
seguridad de la instancia, así que conviene tenerlo bloqueado el menor tiempo posible y siempre en el mismo orden:

1. **Argon2 y cualquier otro cálculo caro, fuera de la transacción.** Las verificaciones de contraseña y los hashes se
   hacen antes de abrirla: §3 (canje), §5 (contraseña propia), registro (§2) y traspaso de Owner (§8).
2. **Primero, las filas de `app_user`** implicadas, en orden de `id`.
3. **Después, las filas de la operación**: invitación, reset, sesiones y concesiones.
4. **El último, `security_journal_state`**, justo antes del commit, para incrementar la generación e insertar el espejo.

Con ese orden, dos operaciones sobre usuarios distintos sólo coinciden en el contador, y lo tienen bloqueado lo que dura
un `UPDATE` y un `INSERT`. Una prueba de concurrencia con dos operaciones cruzadas no debe interbloquear.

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
2. En la transacción de la operación, con el contador bloqueado el último: `journal_generation += 1`, fila espejo con
   `journaled_at = NULL`, y commit.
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
  que en §5 (D-328.4), y se verifica **antes** de abrir la transacción (N5). El destino tiene que ser **Admin y
  `active`**, y distinto del actor.
- **Una transacción**, en este orden:
  1. `FOR UPDATE` sobre las dos filas de `app_user`, en orden de `id` para no interbloquear;
  2. degradar al Owner actual a `admin`;
  3. promover al destino a `owner`;
  4. incrementar `permissions_version` de ambos;
  5. revocar las sesiones del **nuevo** Owner (ADR-0006 §2);
  6. revocar los resets pendientes y las invitaciones de Admin que emitió el saliente (A3, A4);
  7. escribir `owner.transfer` en la auditoría y, con el contador bloqueado el último, `owner_transferred` en el diario;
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
| `0055` | `invitation` y `credential_reset`, con `failed_attempts` (N2) | `S/I/U/D` en ambas | `S` y `DELETE` en ambas (purga de 30 días) |
| `0056` | `app_user.email` nullable (D-331.4); `app_user.subject_digest` y `digest_key_version` con índice único y el disparador completo de N3 (H1) | sin cambios | — |
| `0057` | `security_journal_state` (fila única) y `security_journal_entry` | `S/I/U` (`U` sólo para `journaled_at` y el contador) | ninguno |
| `0058` | `delete_user_account(...)` `SECURITY DEFINER`, con la lista de permitidos de N1; `REVOKE TEMPORARY … FROM PUBLIC` si ninguna pieza lo necesita (A1) | `EXECUTE` | ninguno |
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
  de quien lo emitió y acotan lo que puede hacer quien tiene un código válido. El código que da acceso a una cuenta
  existente (reset) no pasa nunca por el servidor.
- **§4** elimina el problema de las cabeceras en lugar de mitigarlo, y valida lo que aporta el cliente como dato no
  confiable.
- **§6** fija el formato una sola vez y antes de que exista una sola línea, que es lo que D-105 pedía por ser
  append-only. Unificar el contador hace la detección de restauraciones más fuerte sin coste. El orden de bloqueo fijo
  impide que ese contador único sea un cuello de botella o una fuente de interbloqueos. Dejar pasar las operaciones
  restrictivas con el diario caído prioriza contener sobre registrar, que es el orden correcto en un incidente.
- **§7** usa el canal que ya existe y no construye una caché que el código ya no necesita.

## Consequences

**Positivas**

- La CLI y la API borran con el mismo código y las mismas garantías.
- El diario nace completo (escritor, espejo, encadenado, vaciado ordenado y checkpoint), y M25 sólo tiene que leerlo.
- Ninguna ruta pública nueva sirve para enumerar códigos o cuentas, y un código válido no da intentos ilimitados.
- Una invitación o un reset nunca valen más que la autoridad actual de quien los emitió.
- El código de reset no aparece en ningún registro de servidor ni de proxy.

**Negativas**

- La corrección del digest se confía a la aplicación una vez, al crear el usuario (H1). Un digest mal calculado en ese
  momento no se detecta hasta la reconciliación.
- Escribir el checkpoint en el volumen del llavero amplía lo que `api` escribe allí, que hasta ahora era sólo la clave
  generada en el primer arranque.
- Con el volumen `instance` roto, las operaciones expansivas y el borrado responden `503`. Las restrictivas siguen, pero
  sin línea en el diario hasta que se repare (B1).
- Entre el commit y el anexado queda la ventana residual de ADR-0004 §8.2, ahora para los ocho tipos.
- El relleno del digest de las cuentas existentes añade un paso a la preparación de `api`.
- La página `/reset` es la única superficie de Melora servida con JavaScript, aunque sea un script fijado por hash y sin
  red.
- Las dos páginas no son simétricas (código en la ruta en una y en el fragmento en la otra), y la redacción de registros
  sólo se necesita en `/invite`.

## Riesgos aceptados, con la severidad afinada

| Riesgo | Severidad | Por qué se acepta | Mitigación |
|---|---|---|---|
| **El código de invitación va en la ruta** (`/invite/{código}`) | **Baja-media** | Quien la intercepte crea una cuenta **nueva** con el rol ofrecido. No toma ninguna cuenta existente, y el invitado legítimo se entera porque el código ya no le vale. Lo verán el proxy (Cloudflare) y el historial del navegador | Un solo uso, 7 días, revocable, emisor revalidado (A4, N4), tope de fallos (N2), el alta visible y auditada, y la ruta redactada en los registros de Melora |
| **El código de reset viaja en el mensaje fuera de banda** (`/reset#<código>`) | **Baja-media** | El fragmento saca el código de los servidores, del túnel y de los registros (D-332.2): **el riesgo de la ruta desaparece**. Queda lo inherente a entregar un secreto fuera de banda: el canal de mensajería y sus vistas previas ven la URL entera. Quien lo intercepte se queda con una cuenta existente, hasta Admin, durante 24 h, si lo canjea antes que el legítimo | Un solo uso, 24 h, revocación al emitir otro (§3), autoridad actual revalidada al canjear (A3, N5), tope de fallos (N2), el script borra el fragmento del historial, el canje se audita, y revoca todas las sesiones, así que el legítimo nota que lo han echado |
| **Detrás del túnel sin M26, el límite por IP es global** | Baja (denegación de servicio, no fuerza bruta) | Con 128 bits por código, la fuerza bruta no es viable con ningún límite. Lo que se pierde es que un tercero agote el cupo compartido | Sólo los códigos canjeables ahora se eximen del cupo, con tope de fallos por código (N2). Revisar al cerrar M26 (D-109) |
| **Un Admin puede tomar la cuenta de un Listener mediante un reset** | Baja | Es inherente a `users.manage`: quien gestiona cuentas puede restablecerlas, igual que en Jellyfin o Navidrome | Reautenticación al emitir, auditoría de emisión y de canje, y el Listener pierde sus sesiones al canjear, así que lo nota |
| **Un `melora_app` comprometido puede «resucitar» a un usuario borrado** (C2 de la auditoría de M24a-5 S1a, aceptado por el owner el 2026-11-08) | Baja | En la misma transacción del borrado, puede volver a insertar `app_user` con el mismo `id` y un digest inventado: el usuario sigue vivo con su auditoría seudonimizada. La base no puede comprobar que el digest sea el HMAC correcto (límite H1), y quien ya escribe así en la base puede hacer cosas peores. Cerrarlo exigiría guardar los `id` borrados, que choca con D-88 | La función exige una entrada `users.delete` legítima de la propia transacción (A2, N1); el borrado queda en la auditoría y en el diario de seguridad. Ninguna de las dos detecta la reinserción por sí sola: la mitigación real es no dejar que se comprometa `melora_app` |

## Preguntas para el owner

Ninguna pendiente:

- D-331 resolvió P-1 a P-4;
- D-332 resolvió W3 (retirada) y el fragmento (sólo en el reset).

Lo único que propone este ADR por su cuenta, y queda dicho como propio:

- el contenido de la página `/reset` sin JavaScript;
- que el campo de canje de la app acepte el enlace entero;
- el tope de 10 fallos por código.

## Validation / revisit trigger

- Las pruebas de §1, incluidos el ataque I1 por la función y el de la tabla temporal sombra, en rojo al quitar la
  protección y en verde con ella.
- La comprobación del `users.delete` de la misma transacción, probada con y sin savepoint, y la lista de permitidos del
  actor `system` (N1).
- El disparador del digest, con todos los casos de N3.
- Las pruebas de A3, A4, N4 y N5: un reset o una invitación emitidos antes de un cambio de rol, una desactivación, un
  traspaso o la pérdida de `users.manage` no valen después, y `preview` lo dice.
- Las pruebas de N2: un código caducado no se exime del cupo; un fallo por política no calcula Argon2; el tope revoca el
  código.
- La página `/reset`: hash de la CSP fijado por prueba, ningún otro script, `/reset/{algo}` responde `404` y se redacta.
- El conjunto exacto de rutas públicas contiene las cinco nuevas (`preview`, `register`, `redeem`, `/invite/{código}` y
  `/reset`) y nada más.
- El vaciado del diario con dos escritores concurrentes deja el fichero en orden, y dos operaciones de seguridad
  cruzadas no interbloquean.
- Revisar §4 y los límites por IP al cerrar M26 (D-109).
- Revisar §6 si M25, al implementar la lectura, encuentra que algún `payload` no basta para reaplicar.

## Nota de cierre, 2026-12-06 (M26 P10 y P11)

M26 P10 y P11 cierran la revisión que §4 y la tabla de riesgos dejaban para M26 (D-109):

- **Qué cambió.** La variable `MELORA_TRUSTED_PROXIES` (IP o CIDR, validada al arrancar) activa el
  `ProxyHeadersMiddleware` de Uvicorn solo para esos orígenes, y el middleware reescribe `scope["client"]` con la IP
  más a la derecha que no sea de confianza. Sin la variable no se lee ninguna `X-Forwarded-*` (`proxy_headers=False`)
  y el comportamiento es el de antes. `RateLimitMiddleware` y las rutas que usan `client_rate_limit_key` no leen
  la cabecera: reciben la IP real porque `scope["client"]` ya viene reescrito. Detrás del túnel con la variable bien
  puesta, el límite por IP deja de ser global; sin ella, el riesgo «el límite por IP es global» sigue como estaba.
- **Exenciones de N2.** Siguen siendo correctas con IP real: se eximen del cupo de 5/h solo los códigos canjeables
  ahora, y el cupo de 5/min por IP de la ruta se aplica a toda petición. Con IP real el cupo deja de agotarse entre
  clientes distintos, que es lo que la tabla de riesgos pedía revisar. Salvedad de despliegue: si el proxy de
  confianza reenvía `X-Forwarded-For` sin añadir la IP que ve, quien controle el último elemento elige su cubo y
  esquiva los cupos por IP; también un elemento que no es IP se entrega tal cual y cuenta como cubo propio, sin
  excepción.
- **Ninguna IP completa se persiste (D-444).** El limitador y los cupos de las rutas que usan `client_rate_limit_key`
  guardan la clave solo en memoria del proceso; no se guarda en base. El log de acceso de Uvicorn sí registra al
  cliente, pero solo su red (/24 en IPv4, /48 en IPv6, sin puerto); un valor que no sea IP se escribe como `?`.
