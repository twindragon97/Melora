# M4 — Sesión, refresh, "Remember this device" y logout: especificación operativa

Milestone **M4** de `docs/implementation-plan.md`: la primera vez que el token
emitido en M3 sirve para algo.

Deriva de **ADR-0006 §3, §5, §6 y §11**, **ADR-0011 §1, §2, §5 y §6** y
**ADR-0016 punto 8**; no reabre nada que esos ADR ya decidan, solo fija los
valores concretos, los nombres, los códigos de error y el reparto de trabajo.
Cuando una decisión es de esta especificación y no de un ADR, se dice
explícitamente y se justifica.

Estado: **propuesta** (2026-09-25). Requiere el APROBADO del owner antes de
empezar.

---

## 0. De dónde parte M4

M3 se cerró y el owner lo aprobó el **2026-09-25**
(`docs/quality/milestones.md`, entrada M3). Lo que dejó:

- `POST /api/v1/auth/login` emite un **access token opaco de 256 bits**, TTL
  **900 s**, persistido como **SHA-256** en `session.access_token_hash`.
- Las tablas `app_user` y `session` existen. `session` ya tiene
  `remember_device`, `device_name`, `platform`, `revoked_at`, `revoke_reason` y
  `reauth_at` (m3-login §5.2), las tres últimas **sin escritor**.
- El cliente guarda el token **solo en memoria** y **no** tiene interceptor
  (ADR-0016 punto 8 lo sitúa aquí).
- **Ningún endpoint exige el token.** Es la frase que resume M3: la credencial
  existe, está bien construida y no sirve para nada.

### 0.1 Las dos deudas que M3 dirigió explícitamente a M4

**Deuda 1 — validar la sesión debe comprobar el estado de la cuenta.**
Verificado en M3 (hallazgo informativo 4 de la auditoría de seguridad,
m3-login §8.6 punto 15): al desactivar una cuenta después de emitir su sesión,
la fila sigue con `revoked_at = NULL` y el token valdría hasta caducar.
**Se resuelve en §3.2**: la consulta de validación es un `JOIN` contra
`app_user` y exige `status = 'active'`; además, desactivar una cuenta revoca
sus sesiones en la misma transacción (§6.4), de modo que el fallo se corrige
por los dos lados. La segunda parte no tiene escritor hasta M24a —nada
desactiva usuarios todavía—, pero la comprobación de validación sí protege hoy
contra una desactivación hecha a mano en la base de datos, que es exactamente
el caso que la auditoría reprodujo.

**Deuda 2 — el nombre de dispositivo y la plataforma ya se guardan.**
Corrección B5 de la revisión de código de M3: el cliente envía `device_name`
(etiqueta por plataforma) y `platform`. La lista de dispositivos de §7.4 se
apoya en datos reales; antes toda fila nacía como `"Unknown device"` /
`"unknown"` y la lista habría arrancado inútil sobre datos ya guardados.

---

## 1. Qué es M4

Que la sesión **exista de verdad**: que el servidor exija el Bearer, que el
cliente sepa renovarlo sin molestar al usuario, que "Remember this device"
signifique algo al abrir la app al día siguiente, y que cerrar sesión cierre
algo.

**Dentro:**

- **Servidor**
  - Dependencia de validación de sesión y **router que deniega por defecto**
    (ADR-0011 §6), con prueba de arquitectura.
  - Comprobación de caducidad, revocación **y estado de la cuenta** (deuda 1).
  - Tabla `refresh_token` con familias, estados y `replaced_by` (ADR-0006 §6).
  - `POST /api/v1/auth/refresh`: rotación, ventana de gracia y detección de
    reutilización.
  - `POST /api/v1/auth/logout`.
  - `GET /api/v1/me/sessions`, `DELETE /api/v1/me/sessions/{session_id}`,
    `POST /api/v1/me/sessions/revoke` con `scope = others | all`.
  - Emisión del refresh token en `login`, con TTL según `remember_device`.
  - `last_seen_at` con escritura real (§3.4).
- **Cliente**
  - Interceptor de sesión de ADR-0016 punto 8: `Authorization: Bearer` en toda
    petición autenticada y **refresco único bajo varios `401` concurrentes**
    (§8.2, requisitos R-C1 a R-C8).
  - Persistencia del refresh token en almacenamiento seguro **solo** con
    "Remember this device" marcado, lo que implica una dependencia nueva y su
    ADR (§8.3).
  - Reanudación de sesión al arrancar la app.
  - Lista de dispositivos real en la pantalla aprobada de Ajustes → Cuenta, y
    los dos "Sign out" contra el servidor.
  - Muerte de sesión: qué ve el usuario (§8.5).

**Fuera, y no es un fallo:**

- **M5** — `GET /api/v1/me/bootstrap`, `permissions[]`, `permissions_version`,
  paquetes de rol, `canActOn`. **La frontera importa y se dice entera en §1.1.**
- **M5b** — auditoría. El evento `security.refresh_reuse_detected` que
  ADR-0006 §13.5 exige como entrada de auditoría **no se puede escribir en M4**
  porque no existe `audit_event`; se emite como log estructurado y queda como
  limitación (§10, punto 3).
- **`POST /api/v1/auth/reauth`** (ADR-0006 §8). Existe `session.reauth_at`
  desde M3, pero **ninguna operación crítica existe todavía**: transferencia de
  Owner, eliminar usuarios, credenciales de proveedor y cambio de contraseña
  son M24a y posteriores. Escribir hoy el endpoint sería escribir la cerradura
  antes que la puerta.
- **Tickets de media** (ADR-0006 §9): no hay audio ni artwork que autorizar.
- **Caché de sesiones en proceso e invalidación por `LISTEN/NOTIFY`**: ver
  §3.3, donde se explica por qué se difiere y qué garantía **no** se pierde.
- Cambio de contraseña (que revoca las demás sesiones, ADR-0006 §4),
  desactivación de usuarios, invitaciones, registro, recuperación de acceso,
  segundo factor.
- Renombrar un dispositivo desde la app: no hay control aprobado para ello.

### 1.1 La frontera con los permisos, dicha explícitamente

**M4 hace que la sesión exista y se valide. M4 no autoriza nada.**

Concretamente:

- La dependencia de validación responde a una sola pregunta: *¿quién es el
  portador de este token y su sesión sigue viva?* Devuelve `user_id`,
  `session_id`, `role` y `status` **leídos**, y nada más.
- **Ningún endpoint de M4 comprueba un permiso.** `GET /me/sessions` y sus
  operaciones de revocación actúan sobre datos del propio solicitante: por
  ADR-0011 §1, el espacio `/me/…` es lo privado del solicitante y no requiere
  permiso. No hay `403` en todo M4 salvo el que pueda venir de una regla
  futura; el rechazo de M4 es siempre `401` o `404`.
- `role` se lee para poder incluirlo en un futuro `403`, **no** se compara
  contra cadenas (ADR-0006 §1: la comprobación nunca compara nombres de rol) y
  **no** viaja al cliente. Lo que el usuario puede hacer sale en `permissions[]`
  de `/me/bootstrap`, que es M5 (D-87).
- El cliente sigue rellenando `permissions` con el conjunto de demostración de
  `mock_users` (m3-login §6.4, P5 respondida por el owner). Sigue sin autorizar
  nada: en M4 tampoco existe ninguna decisión de servidor que dependa de él.

Dicho al revés: al terminar M4, un usuario autenticado puede llamar a cualquier
endpoint que exista, y los que existen son los suyos. La primera vez que el
servidor diga "esto no puedes hacerlo" es M5.

---

## 2. Esquema: migración `0004_sessions`

`down_revision = "0003_single_owner"`. Aplicada por `melora_owner` bajo la clave
1, con el patrón ya escrito en `data/migrate.py`, y **la migración concede sus
propios permisos** al final de su `upgrade()`, con el nombre de rol validado
contra `_VALID_ROLE_NAME` antes de interpolarlo.

### 2.1 Columnas nuevas en `session`

| Columna | Tipo | Regla |
|---|---|---|
| `expires_at` | `timestamptz NOT NULL` | **Cuándo muere la sesión entera**, no el access token. Se recalcula en cada rotación como `min(absolute_expires_at, now() + refresh_ttl)` (§4.3) |
| `absolute_expires_at` | `timestamptz NOT NULL` | Tope duro fijado al iniciar sesión: `created_at + 180 días` con `remember_device = true`, `created_at + 24 h` sin él (§5) |

Ambas se rellenan en la migración para las filas existentes con
`created_at + interval '24 hours'`, que es el peor caso y deja muertas las
sesiones de M3 que sigan vivas. Es lo correcto: esas sesiones no tienen refresh
token y no pueden sobrevivir a M4 de ninguna forma útil.

Una sesión está **viva** si y solo si `revoked_at IS NULL AND now() <
expires_at`. Una sola condición, usada por la validación (§3), por la lista de
dispositivos (§7.4) y por el refresh (§4). Decisión de esta especificación:
tener dos criterios distintos de "sesión viva" en tres sitios es exactamente
como se escriben los agujeros de revocación.

Índice nuevo: `ix_session_user_alive` sobre `(user_id, expires_at)` con
`WHERE revoked_at IS NULL`, que es la consulta de la lista de dispositivos.

### 2.2 Tabla `refresh_token`

`refresh_token` = `(session_id, secreto de 256 bits)`, guardado **solo como
hash** (ADR-0006 §6, ADR-0004 §6).

| Columna | Tipo | Regla |
|---|---|---|
| `id` | `uuid` PK | Generado por la aplicación, como en M3 |
| `session_id` | `uuid NOT NULL REFERENCES session(id) ON DELETE CASCADE` | La **familia** es la sesión (ADR-0006 §6) |
| `token_hash` | `bytea NOT NULL UNIQUE` | SHA-256 (32 bytes) de la **cadena presentada completa** (§4.1) |
| `status` | `text NOT NULL` | `CHECK (status IN ('active','rotated','revoked'))` |
| `replaced_by` | `uuid NULL REFERENCES refresh_token(id)` | Solo lo tiene un `rotated` |
| `created_at` | `timestamptz NOT NULL` | |
| `expires_at` | `timestamptz NOT NULL` | `min(now() + ttl, session.absolute_expires_at)` |
| `used_at` | `timestamptz NULL` | Instante de la rotación. Es lo que mide la ventana de gracia |
| `revoked_at` | `timestamptz NULL` | |
| `revoke_reason` | `text NULL` | Conjunto cerrado, §6.3 |

Índices: el único de `token_hash` (por el que se busca) e
`ix_refresh_token_session_id` sobre `session_id` (revocar la familia).

Invariante, y es la que hace que la detección de reutilización sea fiable:
**como máximo un `active` por sesión**, impuesto en base de datos con
`ux_refresh_token_one_active UNIQUE (session_id) WHERE status = 'active'`. Con
él, dos rotaciones concurrentes no pueden dejar dos tokens vivos ni siquiera si
la lógica de aplicación se equivoca. Es la misma técnica del índice parcial de
un solo Owner (m3-login §5.1): la invariante peligrosa vive en el esquema.

**`refresh_token` no lleva `user_id`.** No entra, por tanto, en el registro de
tablas por usuario de ADR-0004 §7 / m3-login §5.3, cuyo criterio es "tiene
columna `user_id`". El borrado del usuario llega por la cascada
`app_user → session → refresh_token`. Se deja un comentario en el módulo del
registro explicando por qué no está, para que la próxima revisión no lo tome
por un olvido.

### 2.3 Permisos

```
GRANT SELECT, INSERT, UPDATE, DELETE ON refresh_token TO "<melora_app>";
```

Nada para `melora_worker` (ADR-0004 §7.1). Sin `TRUNCATE`, `TRIGGER` ni
`ALTER`. La prueba de permisos de rol de M3 se amplía a la tabla nueva.

---

## 3. La validación de sesión

### 3.1 Dónde vive

Una dependencia de FastAPI, `require_session`, en
`interfaces/http/authentication.py`, que devuelve un valor inmutable
`AuthenticatedSession(user_id, session_id, role, remember_device)`. Es el
**único** sitio del servidor que lee `Authorization`.

**El router deniega por defecto** (ADR-0011 §6, regla estructural). M4 lo
convierte en propiedad comprobada, no en afirmación:

- Toda ruta declarada que **no** esté en `interfaces/http/public_endpoints.py`
  debe depender de `require_session`.
- **Prueba de arquitectura AT-6** (nueva): recorre las rutas registradas en la
  aplicación, resta la lista pública y falla la build si alguna carece de la
  dependencia. Sin esta prueba, "el router deniega por defecto" es una frase de
  documento; con ella, olvidarse del Bearer en un endpoint nuevo rompe CI.
- `POST /api/v1/auth/refresh` se **añade** a `public_endpoints.py`, donde ya
  están el handshake, el liveness y el login (ADR-0011 §6 lo lista como
  público: no lleva Bearer). Es el tercer y último endpoint público que M4
  toca.

### 3.2 Qué comprueba — resuelve la deuda 1

Una sola consulta, por el índice único de `access_token_hash`:

```sql
SELECT s.id, s.user_id, s.expires_at, s.revoked_at, s.access_token_expires_at,
       s.remember_device, s.last_seen_at, u.role, u.status
FROM session s JOIN app_user u ON u.id = s.user_id
WHERE s.access_token_hash = :hash
```

Y después, en este orden:

| Comprobación | Resultado si falla |
|---|---|
| Cabecera `Authorization: Bearer <token>` presente y con forma | `401 auth.token_missing` |
| Existe fila con ese hash | `401 auth.token_invalid` |
| `now() < access_token_expires_at` | `401 auth.token_expired` |
| **`app_user.status = 'active'`** | `401 auth.account_disabled` (M24a-2, `9d933881`; antes `auth.session_revoked`) |
| `session.revoked_at IS NULL` | `401 auth.session_revoked` |
| `now() < session.expires_at` | `401 auth.session_revoked` |

**Enmienda de M24a-2.** La comprobación de la cuenta pasa por delante de las de la sesión y tiene código propio, para que el cliente
pueda decir que la cuenta se desactivó: desactivar también revoca las sesiones, y si fuera después siempre ganaría
`session_revoked`. Sólo la ve quien presenta un token que ya existe en la base (un token desconocido se queda en
`token_invalid`), y el login sigue igual de genérico. Quien conserve un token viejo de su propia cuenta puede saber si
hoy está desactivada: riesgo bajo aceptado (mejoras §48c).

La última fila **es la deuda 1**. No es una comprobación de cortesía: sin ella,
desactivar una cuenta no la desconecta hasta que su access token caduque solo,
que es literalmente el hallazgo que M3 verificó.

Por qué `auth.token_expired` se distingue de `auth.token_invalid`: el
interceptor del cliente (§8.2) necesita saber si merece la pena refrescar. No
es una fuga —quien recibe la respuesta ya tenía el token— y evita que el
cliente refresque contra tokens basura. Y por qué revocación, sesión caducada y
cuenta no activa comparten **un solo** `code`: son tres formas de "esta sesión
se acabó", el cliente hace lo mismo con las tres (ir al login sin refrescar) y
distinguirlas le diría a quien robó un token si la cuenta sigue existiendo.

El token en claro **nunca** se registra, ni truncado. El log de una petición
autenticada lleva `user_id` y `session_id`, que no son credenciales.

### 3.3 La caché en proceso: **no entra en M4**, y por qué

ADR-0006 §5 describe la validación como "búsqueda por hash contra una caché de
sesiones en proceso, refrescada por `LISTEN/NOTIFY`". **M4 no la implementa**:
valida con una lectura indexada a la base de datos en cada petición
autenticada.

Decisión de esta especificación, con su razón:

1. **La garantía del ADR no se debilita, se refuerza.** Lo que §5 promete es
   que revocar surta efecto en **menos de un segundo**. Sin caché, surte efecto
   en la siguiente petición, siempre, en todos los procesos, sin depender de
   que llegue un `NOTIFY`. Las propias consecuencias negativas del ADR avisan
   de lo contrario: "un fallo de `NOTIFY` retrasaría una revocación hasta la
   recarga periódica".
2. **La caché es la mitigación de un coste que todavía no se ha medido.** El
   ADR la propone como tal ("coste: una lectura por petición, **mitigable** con
   caché en proceso") para una instancia autohospedada de decenas de usuarios.
   Una lectura por PK indexada frente a los 200–500 ms de Argon2id que ese
   mismo despliegue ya acepta en cada login no es el cuello de botella.
3. **Es el punto exacto donde se abren los agujeros de invalidación.** Una
   caché con invalidación mal hecha convierte la revocación autoritativa —el
   motivo entero por el que se eligió token opaco frente a JWT— en un JWT peor.
   Añadirla sin una necesidad medida es tomar el riesgo sin cobrar el beneficio.
4. **No hay dependencia bloqueada.** `asyncpg` (ya en el `pyproject.toml`)
   soporta `LISTEN/NOTIFY` de forma nativa: añadir la caché después no exige
   dependencia nueva, ADR nuevo ni cambio de contrato. Es aditivo.

**Disparador explícito de revisión**, para que esto no se quede en "algún día":
se implementa la caché cuando una medida real sobre el servidor del owner
muestre que la lectura de sesión supera el **10 %** de la latencia mediana de
una petición autenticada típica, o cuando la instancia pase de **20 usuarios
activos simultáneos**. Queda anotado en §10 como limitación conocida y en el
informe de M4.

Si el owner prefiere que ADR-0006 §5 y la realidad no discrepen ni un
milestone, la forma correcta es una **nota de revisión en ADR-0006 §5** que
diga que la caché llega con la necesidad medida. No hace falta un ADR nuevo: no
cambia el modelo de token, ni el mecanismo, ni una dependencia.

### 3.4 `last_seen_at`

La lista de dispositivos necesita un "visto por última vez" creíble; escribir
en cada petición es una escritura por lectura.

Regla: se actualiza **como mucho una vez cada 60 s por sesión**
(`MELORA_SESSION_LAST_SEEN_THROTTLE_SECONDS`, por defecto `60`), con
`UPDATE session SET last_seen_at = now() WHERE id = :id AND last_seen_at <
now() - :throttle`, lanzado **después** de responder y sin bloquear la
respuesta. Un refresh correcto lo actualiza siempre.

Consecuencia asumida: el "hace N minutos" de la lista puede ir hasta un minuto
por detrás. Es exactamente la precisión que esa pantalla necesita.

---

## 4. Refresh rotatorio y detección de reutilización

Es la parte con más consecuencia del milestone: hacerla mal **revoca la sesión
de un usuario que no hizo nada**.

### 4.1 Forma del token

Cadena `"<session_id sin guiones>.<secreto base64url de 43 caracteres>"`, donde
el secreto son **256 bits de un CSPRNG**. Se persiste **solo** el
`SHA-256(cadena completa)`.

Por qué el `session_id` viaja en claro en el prefijo: ADR-0011 §6 fija el
límite del endpoint en **60/min por sesión**, y para aplicar un límite por
sesión hay que saber de qué sesión se trata **antes** de validar. El prefijo es
solo la clave del contador; la autenticación la da el hash de la cadena
completa, de modo que manipular el prefijo produce un hash que no existe. Un
`session_id` no es un secreto: el cliente ya lo recibe en la respuesta del
login desde M3.

### 4.2 Camino correcto

En **una** transacción:

1. `UPDATE refresh_token SET status='rotated', used_at=now(), replaced_by=:new_id
   WHERE token_hash=:h AND status='active' RETURNING id, session_id, expires_at`.
   Si devuelve 0 filas, no es el camino correcto: va a §4.4.
2. Se comprueba `expires_at`, la sesión viva (§2.1) y `app_user.status =
   'active'`. Lo mismo que valida el Bearer: un refresh no puede resucitar la
   sesión de una cuenta desactivada.
3. Se inserta el nuevo `refresh_token` con `status='active'`, `id=:new_id` y
   `expires_at = min(now() + ttl, session.absolute_expires_at)`.
4. Se **sustituye** el access token de la sesión: nuevos
   `access_token_hash` y `access_token_expires_at`. El anterior muere en el
   acto. M3 eligió un solo access token por sesión como columna (§5.2) y M4
   confirma que basta; es además lo que hace que la revocación sea nítida.
5. Se recalcula `session.expires_at` y se escribe `last_seen_at`.

La atomicidad la garantiza el `UPDATE … WHERE status='active'` más el índice
único parcial de §2.2: de dos rotaciones simultáneas con el mismo token, **una
sola** gana. La perdedora cae en §4.3, no en §4.4. Es el requisito verificable
más importante del servidor en M4.

### 4.3 Ventana de gracia — y una desviación consciente del ADR

ADR-0006 §6 exige: reutilizar el token inmediatamente anterior **dentro de 10
segundos y desde la misma sesión** no dispara la revocación, y devuelve "de
forma idempotente el mismo par ya emitido". Sin esto, una red móvil que corta
la respuesta del refresh deja al usuario fuera de su cuenta con regularidad.

**El requisito de seguridad se cumple entero. La forma de cumplirlo cambia**, y
es decisión de esta especificación:

> Presentar un token `rotated` cuyo `used_at` esté dentro de la ventana de
> gracia **no revoca nada**: el servidor rota el token `active` **actual de esa
> familia** y devuelve un **par nuevo**, en lugar de devolver byte por byte el
> par emitido antes.

Por qué no se devuelve el mismo par:

- Devolver el par anterior exige **conservar los tokens en claro** durante la
  ventana, en memoria o en la base de datos. Contradice "se guarda solo el
  hash" (ADR-0006 §6, ADR-0004 §6) y crea, para ahorrar un caso raro, el único
  lugar del sistema donde vive una credencial descifrable.
- Y no funcionaría con más de un proceso `melora-api`: el reintento puede caer
  en otro proceso, fallar la caché en memoria y acabar tratado como
  reutilización, que es precisamente el desastre que la gracia existe para
  evitar.

Lo que se conserva intacto: un reintento tras un corte de red **no** revoca la
familia y el cliente acaba con un par usable. Lo que cambia: el cliente puede
recibir dos pares distintos si reintenta, y debe quedarse con el último —que ya
es su comportamiento normal—. El intercambio de seguridad que ADR-0006 aceptó
("un atacante que use el token robado dentro de esa ventana pasa
desapercibido") es **el mismo**, ni mayor ni menor.

Valor: `MELORA_REFRESH_REUSE_GRACE_SECONDS`, por defecto **60** (era 10 hasta la
auditoría de seguridad de este milestone). Ponerlo a `0` desactiva la gracia,
como pide el ADR.

**Por qué 60 y no los 10 del ADR.** La ventana se mide contra el `used_at` que
escribe el **servidor**, no contra el intento del cliente: un cliente que no
consiga reintentar dentro de la ventana no tiene gracia en absoluto. Diez
segundos es un tiempo rutinario para un móvil que entra en un túnel o un
portátil que se suspende, así que la ventana no cubría el caso que existe para
cubrir. Se consideró y **se descartó** la alternativa de tolerar por cadena
—aceptar un `rotated` cuyo `replaced_by` siga siendo el `active` actual, sin
mirar el reloj—: convierte un punto ciego acotado en uno permanente. El
intercambio sigue siendo el que aceptó ADR-0006, solo que con una ventana de un
tamaño realista.

**Lo que la gracia sigue sin cubrir, y hay que decirlo:** un reintento tras
reiniciar la app horas después cae fuera de cualquier ventana razonable y
revoca la familia. El usuario vuelve a entrar con su contraseña. Es el precio
conocido de la rotación con detección de reutilización, no un defecto de esta
implementación.

**Un detalle de implementación que costó encontrar.** La rotación de gracia
rota el `active` actual con un `UPDATE ... WHERE status = 'active'`. Bajo `READ
COMMITTED` —que `data/engine.py` ahora fija explícitamente, porque esta
corrección depende de él— esa sentencia toma su instantánea al empezar: si otra
rotación de la misma familia va por delante, la sentencia espera el bloqueo del
`active` viejo y, al obtenerlo, ese token ya es `rotated` mientras el sustituto
**todavía no es visible**. Cero filas. La implementación lo leía como estado
inexplicable y respondía `session_revoked` a un cliente honesto, 20 de 20
veces. Repetir la sentencia toma una instantánea nueva, que ya ve al sustituto.
Tiene prueba de concurrencia propia, distinta de la del mismo token: son
caminos de código diferentes y la segunda no cubría a la primera.

### 4.4 Reutilización: qué pasa exactamente

Cuando el `UPDATE` de §4.2 no encuentra un `active`, se lee la fila por
`token_hash` y se decide:

| Estado encontrado | Condición | Qué hace el servidor | Respuesta |
|---|---|---|---|
| No existe ninguna fila | — | Nada. Un token desconocido no identifica ninguna familia que revocar | `401 auth.refresh_token_invalid` |
| `rotated` | `now() - used_at <= gracia` y la familia sigue viva | Camino de gracia (§4.3): rota el `active` actual | `200` con par nuevo |
| `rotated` | `now() - used_at > gracia` | **Reutilización** | `401 auth.session_revoked` |
| `revoked` | — | **Reutilización** | `401 auth.session_revoked` |
| `active` pero `expires_at` pasado | — | Marca `revoked` con `revoke_reason='expired'`. **No** es reutilización | `401 auth.refresh_token_expired` |
| cualquiera, con sesión revocada o caducada | — | Nada que revocar | `401 auth.session_revoked` |
| cualquiera, con cuenta no activa (M24a-2) | — | Nada que revocar | `401 auth.account_disabled` |

**Qué se revoca exactamente al detectar reutilización**, en una transacción
(ADR-0006 §6: "se revoca la familia entera (la sesión)"):

1. `session.revoked_at = now()`, `session.revoke_reason = 'refresh_reuse'`.
2. Todos los `refresh_token` de esa `session_id` que no estén ya `revoked`
   pasan a `revoked` con `revoke_reason = 'refresh_reuse'`.
3. El access token vivo de esa sesión deja de valer por §3.2, sin más trabajo.
4. **No se tocan las demás sesiones del usuario.** La familia es la sesión, no
   la cuenta. Revocar todas las sesiones de alguien porque una tuvo un
   reintento raro es convertir la protección en el ataque.
5. Se emite un log estructurado `security.refresh_reuse_detected` con
   `user_id`, `session_id` e instante, y **nada más** (ni tokens, ni hashes).
   Cuando exista `audit_event` (M5b), pasa a ser entrada de auditoría con actor
   `system`, que es lo que exige ADR-0006 §13.5.

**La respuesta es `401 auth.session_revoked`, idéntica a la de una sesión
revocada por cualquier otra causa.** Decisión de esta especificación: un `code`
propio del tipo `auth.refresh_reuse_detected` le diría al atacante que ha
saltado el detector, y no le sirve de nada al cliente legítimo, que en ambos
casos hace lo mismo.

**Lo que M4 no puede hacer de ADR-0006 §6:** "se informa al usuario en su lista
de sesiones y en el siguiente inicio de sesión". No existe ningún elemento
aprobado de la interfaz para ese aviso, y esta especificación no inventa UI.
Queda como limitación (§10, punto 4) y como **pregunta P3**.

### 4.5 Falsos positivos: los tres que hay que descartar con una prueba

1. **Dos peticiones del cliente refrescan a la vez.** Lo impide el interceptor
   (§8.2, R-C1) y, si aun así ocurriera, lo absorbe la gracia (§4.3).
2. **Corte de red tras rotar.** Gracia.
3. **Dos rotaciones concurrentes en el servidor.** El `UPDATE` condicional más
   el índice único parcial dejan una ganadora; la perdedora entra por la
   gracia.

Los tres son pruebas automáticas obligatorias de M4, no comentarios.

---

## 5. "Remember this device": qué cambia de verdad

ADR-0006 §6 lo fija y M4 lo aplica tal cual:

| Modo | Refresh TTL | Tope absoluto de la sesión | Dónde vive el refresh en el cliente | `session.remember_device` |
|---|---|---|---|---|
| **Marcado** | 90 días deslizantes | 180 días desde `created_at` | Almacenamiento seguro del sistema (§8.3) | `true` |
| **Desmarcado** | 24 horas | 24 horas desde `created_at` | **Solo memoria**; se pierde al cerrar la app | `false` |

Variables: `MELORA_REFRESH_TTL_REMEMBERED_DAYS` (90),
`MELORA_SESSION_ABSOLUTE_MAX_DAYS` (180),
`MELORA_REFRESH_TTL_SESSION_HOURS` (24). Nombres coherentes con el prefijo
`MELORA_` de `platform/config.py`.

**Qué cambia de verdad:**

- Con la casilla marcada, cerrar y volver a abrir la app **no pide contraseña**:
  el cliente lee el refresh token del almacenamiento seguro y obtiene un par
  nuevo (§8.4). Es lo único que el usuario percibe, y es todo el sentido de la
  casilla.
- Sin marcar, el refresh token existe igualmente y renueva el access token
  mientras la app está abierta —lo que evita que una sesión de trabajo muera a
  los 15 minutos— pero **muere al cerrar la app**.

**Qué no cambia, y conviene decirlo:**

- **No** vincula el dispositivo a nada: no hay huella, ni identificador de
  dispositivo, ni emparejamiento. D-27 deja el emparejamiento seguro fuera de
  v1, y ADR-0006 §5 prohíbe IP y geolocalización, también derivadas.
- **No** cambia la duración del access token: 900 s en los dos modos.
- **No** es una confianza que el servidor conceda: el servidor **no puede
  obligar al cliente a olvidar**, así que aplica además el TTL corto. Aunque un
  cliente guardara el token indebidamente, la sesión muere igual a las 24 h
  (ADR-0006 §6, literal).
- **No** se puede cambiar de opinión después: la casilla se elige en el login y
  no hay pantalla aprobada para alternarla. Decisión: `remember_device` es
  inmutable durante la vida de la sesión; para cambiarla se cierra sesión y se
  vuelve a entrar.

---

## 6. Logout y revocación

### 6.1 Cerrar **esta** sesión

`POST /api/v1/auth/logout`, autenticado. Revoca la sesión del portador:
`revoked_at = now()`, `revoke_reason = 'user_logout'`, y todos los
`refresh_token` de la familia pasan a `revoked`. El access token muere con la
sesión por §3.2. Respuesta `204`.

Es lo que hay detrás de "Sign out" en Ajustes (móvil y escritorio).

### 6.2 Cerrar **otras** y **todas**

`POST /api/v1/me/sessions/revoke` con `{"scope": "others" | "all"}`:

- `others` — revoca todas las sesiones vivas del usuario **salvo** la actual.
  `revoke_reason = 'user_revoked_others'`.
- `all` — incluye la actual. `revoke_reason = 'user_revoked_all'`. Tras esto el
  portador queda fuera: la respuesta se emite y el token ya no vale para la
  siguiente petición.

`DELETE /api/v1/me/sessions/{session_id}` revoca **una** sesión concreta
(`revoke_reason = 'user_revoked'`). Si es la actual, equivale a logout.

Un solo endpoint con `scope` en vez de dos rutas: ADR-0006 §5 exige las tres
operaciones —cerrar esta, cerrar las demás, cerrar todas— y `scope` es una
enumeración cerrada y ampliable de forma aditiva (ADR-0011 §1 y §5). "Cerrar
esta" tiene ruta propia (`/auth/logout`) porque el cliente la necesita sin
haber cargado la lista de dispositivos.

**`scope: "others"` no tiene control en la interfaz aprobada.** Las cadenas
`profileDevicesSignOutOthers` existen en `AppStrings` pero **no las usa ninguna
pantalla**. El endpoint se implementa porque el ADR lo exige y porque es una
cláusula `WHERE` de diferencia; la interfaz no se toca. Ver **P1**.

### 6.3 Conjunto cerrado de `revoke_reason`

`user_logout` · `user_revoked` · `user_revoked_others` · `user_revoked_all` ·
`refresh_reuse` · `expired` · `account_disabled` ·
**`superseded_by_same_device`** (añadido en M5 por D-96: el mismo usuario
vuelve a entrar desde el mismo aparato, y su sesión anterior en ese aparato
se cierra. Ver `m5-bootstrap-permissions.md` §6).

Es una columna interna: **no se expone en ninguna respuesta de la API** en M4.
Sirve para diagnóstico del operador y para que M5b tenga qué auditar.

### 6.4 Revocación en cascada: qué entra hoy

ADR-0006 §5 obliga a revocar en cascada ante cambio de contraseña, cambio de
rol, desactivación, eliminación, transferencia de Owner y reutilización de
refresh. De esos, **en M4 solo existen dos**:

- **Reutilización de refresh** (§4.4). Implementado.
- **Eliminación de un usuario**: ya funciona por `ON DELETE CASCADE` desde M3.

M4 deja escrita y probada la función interna
`revoke_sessions_for_user(user_id, reason, except_session_id=None)`, que es
donde M24a engancha la desactivación (`account_disabled`) y el cambio de
contraseña. No es abstracción especulativa: las tres operaciones de §6.2 la
usan hoy.

---

## 7. Los contratos

Convenciones de ADR-0011 §1 y §2: `snake_case`, RFC 3339 en UTC,
`application/problem+json` en todo `≥ 400`, **`code` es el contrato**,
`X-Request-Id` siempre, `X-Melora-Client` obligatoria y su puerta de versión
(`426 client.too_old`) activa en todas estas rutas.

Las tres rutas que devuelven credenciales (`login`, `refresh`) llevan
`Cache-Control: no-store`, como ya hace el login de M3. Las demás, el
`private` por defecto.

### 7.1 `POST /api/v1/auth/login` — cambio **aditivo**

La petición no cambia. La respuesta `200` gana dos campos, permitidos dentro de
la misma mayor (ADR-0011 §5) y anticipados por m3-login §3.2:

```json
{
  "access_token": "…",
  "token_type": "Bearer",
  "expires_in": 900,
  "refresh_token": "0f1c2d3e….<secreto>",
  "refresh_expires_in": 7776000,
  "session_id": "0f1c2d3e-…",
  "user": { "id": "…", "username": "…", "display_name": "…" }
}
```

`refresh_expires_in` en segundos: 7 776 000 (90 días) con `remember_device`,
86 400 (24 h) sin él. Errores y límites: sin cambios respecto a m3-login §3.3 y
§3.5.

### 7.2 `POST /api/v1/auth/refresh` — **público**

```json
{ "refresh_token": "0f1c2d3e….<secreto>" }
```

El token va **en el cuerpo, nunca en la URL** ni en una cabecera propia: en la
URL acabaría en logs de proxy e historiales, que es la razón por la que
ADR-0011 §6 ya obliga a lo mismo en la previsualización de invitaciones.

Respuesta `200`: **el mismo cuerpo que el login** menos `user` (que no ha
cambiado y que el cliente ya tiene), con `access_token`, `token_type`,
`expires_in`, `refresh_token`, `refresh_expires_in` y `session_id`.

| Situación | HTTP | `code` |
|---|---|---|
| Token desconocido o mal formado | `401` | `auth.refresh_token_invalid` |
| Token caducado | `401` | `auth.refresh_token_expired` |
| Familia revocada, sesión caducada, **reutilización detectada** | `401` | `auth.session_revoked` |
| Cuenta no activa (M24a-2) | `401` | `auth.account_disabled` |
| Cuerpo mal formado o campo ausente | `422` | `validation_error` |
| Exceso de peticiones | `429` | `rate_limited`, con `Retry-After` y `RateLimit-*` |
| Cliente por debajo del mínimo | `426` | `client.too_old` |
| Base de datos no disponible | `503` | `unavailable`, con `Retry-After` |

**Límites.** ADR-0011 §6 fija **60/min por sesión**; la clave del contador es
el prefijo `session_id` de la cadena presentada. A eso esta especificación
añade **60/min por IP**: sin él, un atacante cambia de prefijo en cada petición
y salta de contador libremente, que es lo que ocurre cuando la clave del
límite la elige quien lo sufre. Es un límite **más** estricto, no una
relajación del que fija el ADR. Los dos contadores viven en memoria del
proceso, con la limitación heredada de M2 y M3.

**Nada de `Idempotency-Key`** (ADR-0011 §4): el refresh no crea una entidad sin
clave natural, y su idempotencia real es la ventana de gracia de §4.3.

### 7.3 `POST /api/v1/auth/logout` — autenticado

Sin cuerpo. Respuesta **`204`** sin contenido.

| Situación | HTTP | `code` |
|---|---|---|
| Sin Bearer válido | `401` | según §3.2 |
| Base de datos no disponible | `503` | `unavailable` |

Regla del cliente, no del servidor: **un `401` al hacer logout se trata como
éxito**. Si la sesión ya estaba muerta, el objetivo ya está cumplido y sacar un
error al usuario por ello sería absurdo.

### 7.4 `GET /api/v1/me/sessions` — autenticado

Primer endpoint del espacio `/me/…`. Devuelve **solo** las sesiones vivas
(§2.1) del solicitante, ordenadas por `last_seen_at` descendente.

```json
{
  "items": [
    {
      "id": "0f1c2d3e-…",
      "device_name": "Pixel 7",
      "platform": "android",
      "created_at": "2026-09-20T10:11:12Z",
      "last_seen_at": "2026-09-25T08:00:00Z",
      "remember_device": true,
      "is_current": true
    }
  ]
}
```

- **No hay `ip`, `location`, `user_agent` ni nada derivado** (D-28, ADR-0006
  §5). No es un olvido y ningún milestone posterior lo añade.
- `device_name` y `platform` son **lo que dijo el cliente** al iniciar sesión
  (deuda 2). No son verificables y no se usan para nada salvo mostrarlos.
- `is_current` se calcula contra el `session_id` del portador.
- Sin paginación: ADR-0011 §3 la exige donde las listas crecen; el número de
  dispositivos de una persona no lo hace. Si algún día lo hiciera, añadir
  `?limit=&cursor=` es aditivo.
- **No lleva `total`** ni ninguna cifra de instancia (D-23).
- `revoke_reason` de sesiones ya revocadas **no se expone**: la lista solo tiene
  vivas.

### 7.5 `DELETE /api/v1/me/sessions/{session_id}` y `POST /api/v1/me/sessions/revoke`

| Endpoint | Cuerpo | `200`/`204` | Errores propios |
|---|---|---|---|
| `DELETE /api/v1/me/sessions/{session_id}` | — | `204` | `404 not_found` si la sesión no existe **o no es del solicitante** (ADR-0011 §2: no filtrar existencia). `422 validation_error` si el identificador no es un UUID |
| `POST /api/v1/me/sessions/revoke` | `{"scope": "others"\|"all"}` | `200` con `{"revoked_count": 3}` | `422 validation_error` si `scope` falta o no está en el conjunto cerrado |

`revoked_count` cuenta solo las que estaban vivas, así que repetir la llamada
devuelve `0`: la operación es idempotente sin cabecera de idempotencia.

Ambos endpoints están limitados por el rate limiting autenticado de ADR-0011
§6: **30/min por usuario**, valor de esta especificación, suficiente para
cualquier uso humano de una pantalla de dispositivos.

---

## 8. El cliente

### 8.1 Lo que se añade

- `data/api/refresh_request.dart`, `refresh_response.dart`,
  `session_list_response.dart` — parseo manual, tolerante a campos desconocidos
  (ADR-0016 punto 9, ADR-0011 §1).
- `data/api/auth_repository.dart` crece con `refresh`, `logout`,
  `listSessions`, `revokeSession` y `revokeSessions`.
- `data/api/session_interceptor.dart` — el interceptor de ADR-0016 punto 8.
  **Solo aquí** se conoce `dio` (la prueba de arquitectura de M2 ya lo obliga).
- `data/token_store.dart` — la única puerta al almacenamiento seguro (§8.3).

### 8.2 El interceptor: requisitos verificables

ADR-0016 punto 8 encarga a M4 exactamente esto, y es el argumento con el que se
eligió `dio`: *"cuando un `401` llega en varias peticiones a la vez, hay que
refrescar una sola vez y reintentar las demás con el token nuevo; refrescar en
paralelo produce rotaciones concurrentes, que el servidor interpreta
—correctamente— como reutilización de un refresh token y revoca la sesión
entera"*.

| # | Requisito | Cómo se verifica |
|---|---|---|
| **R-C1** | **Refresco único.** N peticiones que reciben `401 auth.token_expired` a la vez producen **exactamente un** `POST /auth/refresh` | Transporte simulado que responde `401` a 5 peticiones lanzadas en paralelo y cuenta las llamadas a `/auth/refresh`. La prueba falla si el contador no es **1** |
| **R-C2** | **Cola durante el refresco.** Una petición que empieza mientras hay un refresco en vuelo **espera** y sale con el token nuevo; no se envía con el token que ya se sabe caducado | La misma prueba, con una petición lanzada 10 ms después de las cinco: debe llevar el token nuevo y no generar un segundo refresh |
| **R-C3** | **Un solo reintento.** Cada petición se reintenta **como mucho una vez**. Un `401` después del reintento es sesión muerta, no otro refresco | Prueba con un servidor que responde `401` siempre: exactamente 1 refresh, 1 reintento, y después error de dominio |
| **R-C4** | **Sin recursión.** La propia llamada de refresco **no pasa** por el interceptor | Prueba: un `401` en `/auth/refresh` no dispara otro refresco |
| **R-C5** | **Muerte de sesión.** `401 auth.session_revoked` (en la petición o en el refresco) termina la sesión de inmediato: se borra el token del almacenamiento seguro, se limpia el estado por usuario y se va al login. Las peticiones en cola fallan con un error de dominio y **no** se reintentan | Prueba de controlador: tras `auth.session_revoked`, `phase == authRequired`, `tokens == null` y el almacén seguro queda vacío |
| **R-C6** | **Un fallo de red no mata la sesión.** Si el refresco falla por timeout, DNS, TLS o `5xx` —es decir, **sin respuesta `401`**—, el refresh token **se conserva**, la sesión **no** se cierra y la petición original devuelve "inalcanzable" | Prueba con transporte que lanza timeout en `/auth/refresh`: el token sigue guardado y `phase` sigue en `authenticated` |
| **R-C7** | **Nada de credenciales en logs.** Ni access, ni refresh, ni truncados; `AuthTokens.toString()` sigue redactado (ya en M3) | Prueba que captura la salida de log durante un ciclo completo y busca los dos secretos |
| **R-C8** | **Sin refresco proactivo.** M4 no monta temporizadores: se refresca al recibir `401` y al arrancar la app (§8.4) | Revisión de código; no hay `Timer` en el interceptor |

Implementación: un `Completer` compartido protegido por un cerrojo simple
—patrón estándar del interceptor de `dio`— y una cola de peticiones en espera.
No hace falta nada más elaborado: es un `Future` reutilizado, no un gestor de
concurrencia.

**R-C8 tiene un coste asumido**: la primera petición tras los 15 minutos paga
un viaje de ida y vuelta de más (`401` + refresh + reintento). A cambio, no hay
relojes que desincronizar ni refrescos en segundo plano con la app dormida.

**Enmienda M29 (D-300, ADR-0016):** el interceptor nunca adjunta `Authorization` a un origen distinto del servidor
actual: rechaza la petición en vez de enviarla anónima.

### 8.3 Dónde vive el refresh token — y la dependencia que implica

M3 dejó **todo en memoria** y dijo que esa decisión, con su ADR si hacía falta,
era de M4 (m3-login §6.3). **Cambia:**

| Modo | Access token | Refresh token |
|---|---|---|
| "Remember this device" marcado | Memoria, siempre | **Almacenamiento seguro del sistema** (ADR-0006 §6) |
| Sin marcar | Memoria | **Memoria**; se pierde al cerrar la app |

El access token **nunca** se persiste: dura 900 s y persistirlo es todo riesgo
y ninguna ventaja (m3-login §6.3 sigue vigente en esa mitad).

"Almacenamiento seguro del sistema" significa Keystore/EncryptedSharedPreferences
en Android, Keychain en iOS y macOS, DPAPI en Windows y Secret Service/libsecret
en Linux. Flutter no lo trae de serie: **hace falta una dependencia nueva**, y
`.claude/rules/architecture.md` obliga a registrarla.

> **M4 requiere un ADR nuevo: ADR-0017 — Custodia de credenciales en
> MeloraClient.** Siguiente número libre. Decide: qué paquete
> (`flutter_secure_storage` es el candidato), qué respaldo usa en cada una de
> las cinco plataformas, qué pasa cuando el almacén seguro **no está
> disponible** —en Linux sin `libsecret`, por ejemplo—, y si la ausencia es un
> fallo duro o una degradación a memoria. **Se escribe y se aprueba antes del
> paso 6 del §9**, no después.

Propuesta para ese ADR, para que no salga de cero: degradación explícita. Si el
almacén no está disponible, el refresh token se queda en memoria, la sesión
funciona igual mientras la app esté abierta y se registra un aviso; **no** se
escribe a disco en claro bajo ningún concepto. Lo que no se puede hacer sin
tocar la interfaz aprobada es avisar al usuario de que su "Remember this
device" no se va a cumplir: ver **P4**.

### 8.4 Arranque de la app

Orden en el `SplashScreen` que ya existe:

1. Handshake (M2). Si falla, como hoy.
2. **Si hay refresh token en el almacén seguro:** `POST /auth/refresh`.
   - `200` → `phase = authenticated` con el usuario que devuelva
     `GET /me/sessions`… **no**: la respuesta del refresh no trae `user`
     (§7.2). Decisión: el cliente **persiste junto al refresh token** el
     `user.id`, `username` y `display_name` recibidos en el login —no son
     secretos— y los usa para pintar la app hasta que M5 traiga
     `/me/bootstrap`, que es la fuente correcta. Se guardan en el mismo almacén
     por simplicidad, no por sensibilidad.
   - `401` de cualquier clase → se borra el token guardado y se va al login,
     **sin mensaje de error**: es lo normal tras 90 días.
   - Fallo de red → se va al login con el aviso de servidor inalcanzable y
     **el token se conserva** (R-C6).
3. Si no hay token guardado, login, como hoy.

### 8.5 Las pantallas aprobadas, que **no se rediseñan**

| Pantalla aprobada | Qué cambia por dentro |
|---|---|
| Ajustes → "Sign out" (móvil, `settings_screen.dart:98`; escritorio, `desktop_settings_screen.dart:156`) | Llama a `POST /auth/logout`, borra el almacén seguro, `_clearUserScopedState()` y navega al login. Hoy solo hace lo local |
| Ajustes → Cuenta → "Active sessions" (móvil, `settings_screen.dart:262`) | Se rellena con `GET /me/sessions` en vez de `mock_users.currentUserSessions`. Tocar una fila que no sea la actual llama a `DELETE /me/sessions/{id}` y refresca la lista; el toast existente se mantiene |
| Ajustes → Cuenta → "Sign out everywhere" | `POST /me/sessions/revoke` con `scope: "all"`, y al login |
| Perfil y Ajustes de escritorio: cifra "signed-in devices" | Pasa a contar las sesiones reales |
| Login → casilla "Remember this device" | Por primera vez tiene efecto observable (§5) |

Lo que **no** existe en la interfaz aprobada y por tanto **no se inventa**:
"Sign out of other devices" (P1), lista de dispositivos en escritorio (P2),
aviso de "cerramos tu sesión por actividad sospechosa" (P3) y renombrar un
dispositivo.

**Cuando la sesión muere de verdad** (R-C5), el usuario vuelve a la pantalla de
login con el hueco de error que ya tiene, y un texto nuevo de `AppStrings`:
"Your session ended. Sign in again." Añadir una cadena a `AppStrings` no es
rediseñar una pantalla; inventar un diálogo o una pantalla intermedia sí lo
sería. Si la sesión muere estando la app en segundo plano, el usuario lo
descubre al volver: no hay notificaciones en v1 (D-75).

### 8.6 Andamiaje que M4 retira y el que queda

Se retira:

- `mock_users.currentUserSessions` como fuente de `activeSessions`, y los
  métodos locales `revokeSession`, `revokeAllOtherSessions` y
  `revokeAllSessions` de `SessionController`, que hoy solo editan una lista en
  memoria (`session_controller.dart:549-579`).
- `signOut()` deja de ser puramente local.

Sigue vivo, y hay que decirlo: los `permissions` de demostración (M5), el
`_demoServerProductVersion` (M24b) y el resto del panel `M0 demo states`.

---

## 9. Orden de trabajo

1. **Confirmación de alcance** y respuesta a las preguntas del §11, en
   particular **P4** (ADR-0017) y **P5** (valores).
2. **Servidor — esquema**: migración `0004_sessions`, columnas nuevas de
   `session`, tabla `refresh_token`, índices —incluido el único parcial de un
   solo `active`—, `GRANT`, y la prueba de permisos de rol ampliada.
3. **Servidor — validación**: `require_session`, los seis rechazos de §3.2
   —**con prueba explícita de la deuda 1**: cuenta desactivada ⇒ `401` en la
   siguiente petición—, `last_seen_at` con estrangulamiento, prueba de
   arquitectura AT-6 y registro de `/auth/refresh` en `public_endpoints.py`.
4. **Servidor — refresh**: rotación atómica, ventana de gracia, detección de
   reutilización, revocación de familia y log de seguridad. Con las tres
   pruebas de falso positivo de §4.5 y una prueba de concurrencia real contra
   base de datos.
5. **Servidor — sesiones y logout**: los cuatro endpoints de §7.3 a §7.5 y
   `revoke_sessions_for_user`.
6. **ADR-0017** escrito y aprobado. Bloquea el paso 7.
7. **Cliente — interceptor y almacén**: `session_interceptor.dart`,
   `token_store.dart`, y las pruebas R-C1 a R-C8. **R-C1 y R-C6 son las dos que
   no pueden faltar**: la primera es el motivo por el que existe `dio`, la
   segunda es la que evita echar a la calle a quien pasa por un túnel.
8. **Cliente — pantallas**: arranque con reanudación, lista de dispositivos
   real, los dos "Sign out", el texto de sesión terminada y la retirada del
   andamiaje.
9. **Integración real cliente↔servidor**: login → caducar el access token →
   petición autenticada que se refresca sola; logout; cerrar todas desde otro
   dispositivo y comprobar que el primero cae; reutilización de un refresh ya
   rotado fuera de la gracia y comprobación de que la familia muere.
10. **Code review · revisión de seguridad · OWNER TEST PACKAGE**, partido como
    en M3: lo que ejecuto yo (concurrencia, rotación, permisos de rol, tiempos)
    y lo que juzga el owner (comportamiento visible en la app).

Los pasos 2 a 5 son secuenciales. El 7 puede empezar en cuanto el contrato del
§7 esté congelado y ADR-0017 aprobado, sin esperar al 5.

**La revisión de seguridad es obligatoria.** M4 añade la credencial de vida
larga del producto (90 días), el primer almacenamiento persistente de un
secreto en el dispositivo y la lógica cuyo fallo cierra la sesión de un usuario
inocente.

---

## 10. Limitaciones conocidas que M4 va a dejar

1. **No hay caché de sesiones en proceso ni `LISTEN/NOTIFY`** (§3.3). Cada
   petición autenticada hace una lectura indexada. Es una decisión medida, con
   disparador de revisión explícito, no un olvido.
2. **No hay `POST /auth/reauth`** ni, por tanto, protección de operaciones
   críticas: no existe ninguna todavía. `session.reauth_at` sigue sin escritor,
   como en M3.
3. **La reutilización de refresh no se audita**: solo log estructurado. La
   entrada `security.refresh_reuse_detected` que exige ADR-0006 §13.5 llega con
   M5b y **no se puede rellenar hacia atrás**.
4. **Al usuario no se le dice que su sesión se revocó por reutilización.**
   ADR-0006 §6 lo pide "en su lista de sesiones y en el siguiente inicio de
   sesión"; no hay elemento aprobado de interfaz para ello (P3). Ve el mensaje
   genérico de sesión terminada.
5. **La lista de dispositivos solo existe en móvil.** La pantalla de escritorio
   aprobada tiene "Sign out" y la cifra de dispositivos, no la lista (P2).
6. **No se puede cerrar "las demás" desde la app** aunque el endpoint exista
   (P1).
7. **`device_name` y `platform` son lo que diga el cliente.** Dos móviles del
   mismo modelo aparecen con el mismo nombre y no se pueden renombrar. El
   identificador real de la sesión es su `id`, no la etiqueta.
8. **La cifra "hace N minutos" va hasta un minuto por detrás** por el
   estrangulamiento de `last_seen_at` (§3.4).
9. **La desactivación de cuentas no tiene todavía quién la dispare** desde la
   API (es M24a). La deuda 1 se cierra por el lado de la validación, que es el
   lado que protege; la revocación en cascada queda escrita y probada pero sin
   llamador de producción.
10. **Los contadores de límite siguen en memoria del proceso y no se interpreta
    `X-Forwarded-For`** (heredado de M2 y M3). En `/auth/refresh` pesa menos
    que en el login, porque el contador principal es por sesión.
11. **Un `remember_device` no se puede cambiar sin volver a entrar** (§5).
12. **Sin refresco proactivo** (R-C8): la primera petición tras 15 minutos paga
    un viaje extra.
13. **La ventana de gracia devuelve un par nuevo, no el mismo par** (§4.3).
    Desviación consciente de la letra de ADR-0006 §6, con el requisito de
    seguridad intacto.
14. **El almacén seguro puede no existir** en algún escritorio Linux; el
    comportamiento exacto lo fija ADR-0017 y la interfaz sí avisa (P4). Puede
    además **no contestar** —`libsecret` abriendo un diálogo que nadie
    atiende—, y eso se trata igual: `token_store.dart` se rinde a los 5 s y lo
    da por no disponible, en vez de congelar el login, el arranque y, a través
    del refresco de un solo vuelo, toda petición posterior.
15. **Un solo usuario en la instancia** hasta M24a: "cerrar la sesión de otro
    dispositivo" se prueba con dos dispositivos del mismo Owner, que es
    suficiente, pero el aislamiento entre usuarios sigue sin poder probarse.
16. **La gracia se mide contra el reloj del servidor**, no contra el intento
    del cliente (§4.3).
17. **La batería en vivo (`test_live/`) se ejecuta un fichero por vez.** Los
    tres juntos superan el límite de 5 logins por minuto. Ese límite **no se
    relaja** para acomodar pruebas: bajar una defensa de producción para que el
    andamiaje no moleste es el mismo error que la auditoría de este milestone
    encontró en la exención de AT-4. El contador vive en la memoria del
    proceso, así que entre fichero y fichero basta `docker compose restart api`.
18. **Lo que las pruebas verifican del almacén seguro es el contrato de
    `token_store.dart`**, no el almacén nativo de cada sistema operativo
    (ADR-0017, consecuencias).

---

## 11. Preguntas para el owner

### Respondidas (2026-09-25)

| Pregunta | Respuesta | Consecuencia |
|---|---|---|
| **P1/P2** ¿Hace falta un control visible para cerrar sesión en otros dispositivos? | **Ya existe**: Ajustes → Account → *Active sessions* | Corrección: yo afirmé que no existía, apoyándome en dos búsquedas fallidas (busqué en los prototipos un texto que el diseño escribe de otra forma, y en el código con una mayúscula distinta de la real). La sección está en `MeloraClient/lib/features/settings/settings_screen.dart:264-270`, con **una fila por sesión** y una acción destructiva **Sign out of all**, y sí aparece en el diseño móvil aprobado. **M4 no diseña interfaz nueva: conecta la existente** a los endpoints reales. El escritorio muestra solo el recuento (`desktop_settings_screen.dart:187`) y se queda así. |
| **P3** ¿Qué ve el usuario cuando el servidor cierra su sesión por sospecha de robo? | **Volver al login con un aviso** | Se reutiliza el hueco de mensaje que ya existe bajo los campos del login, con una cadena nueva que explique que la sesión se cerró por seguridad y conviene revisar la contraseña. Sin pantallas nuevas. |
| **P4** ¿Y si el almacén seguro del sistema no existe (algunos Linux)? | **No recordar, y decirlo** | Si no hay dónde guardar la credencial de larga duración de forma segura, la sesión dura lo que dure la app y **se avisa al usuario**, que marcó una casilla que no se va a cumplir. Nunca se escribe una credencial de larga duración en un fichero sin cifrar, ni cifrada con una clave que viva en la misma máquina. Esto entra en ADR-0017 como consecuencia obligatoria. |

Decisiones que tomo yo por no necesitar criterio de producto: **P5** (valores de
arranque: se aceptan los propuestos y quedan como limitación conocida hasta que
haya medidas reales), **P6** y **P7** (las dos discrepancias con ADR-0006 —caché
diferida y semántica de la ventana de gracia— se anotan como notas de revisión
en el propio ADR, para que la próxima lectura del ADR no contradiga al código).

### Hallazgo lateral, no bloqueante

`AppStrings` tiene cuatro cadenas `profileDevices*` (`Devices`,
`Sign out of this device`, `Sign out of other devices`, `Sign out of all
devices`) que **no las usa ninguna pantalla**: la sección real usa
`accountSessions` y `accountSignOutAll`. Son de M0 y están muertas. No se tocan
en M4 salvo que el trabajo pase por ahí; queda anotado.

### Restantes



**P1 — "Sign out of other devices" no tiene control en la interfaz.** Las
cadenas existen en `AppStrings` (`profileDevicesSignOutOthers`) pero ninguna
pantalla las usa. ADR-0006 §5 exige la operación y M4 implementa el endpoint.
¿La dejamos sin control visible (recomendado: la interfaz está aprobada y hoy
se puede cerrar sesión por sesión), o quieres una fila nueva en Ajustes →
Cuenta, que sería una modificación de una pantalla aprobada?

**P2 — Escritorio sin lista de dispositivos.** La pantalla de ajustes de
escritorio aprobada tiene "Sign out" y la cifra de dispositivos, pero no la
lista. Propuesta: dejarlo así en M4 y que la gestión de dispositivos siga
siendo de móvil. ¿Conforme, o quieres que se añada al escritorio?

**P3 — Aviso de sesión revocada por reutilización.** ADR-0006 §6 pide informar
al usuario en su lista de sesiones y en el siguiente inicio de sesión. No hay
elemento aprobado para ese aviso y no lo invento. Opciones: (a) esperar a que
exista auditoría y una pantalla de seguridad (M5b o posterior); (b) reutilizar
el hueco de error del login con un texto distinto —"we ended your session for
security"—, que es una cadena nueva, no una pantalla nueva. Recomendación: (b),
que cuesta una cadena y cumple la mitad del requisito.

**P4 — ADR-0017, custodia de credenciales en el cliente.** M4 necesita guardar
el refresh token en el almacenamiento seguro del sistema, lo que añade una
dependencia. ¿Apruebas que escriba ADR-0017 antes de tocar el cliente y que la
propuesta sea `flutter_secure_storage` con degradación a memoria cuando el
almacén no esté disponible? Subpregunta: cuando degrade, el usuario habrá
marcado "Remember this device" y no se cumplirá. ¿Silencio con aviso en el log
(recomendado, no toca la interfaz) o mensaje visible?

**P5 — Valores de arranque**, todos pendientes de calibración en ADR-0006
(residuo 6): refresh de 90 días deslizantes con tope de 180 con "Remember this
device"; 24 horas sin él; ventana de gracia de 10 s; `last_seen_at` cada 60 s;
60/min por sesión **y** 60/min por IP en `/auth/refresh`; 30/min por usuario en
las operaciones de sesiones. ¿Se aprueban como valores de arranque?

**P6 — La caché de sesiones diferida (§3.3).** Propongo validar contra la base
de datos en cada petición y dejar la caché con `LISTEN/NOTIFY` para cuando haya
una medida que la justifique. Si te parece bien, ¿quieres que añada una nota de
revisión a ADR-0006 §5 para que el ADR y la realidad no discrepen, o prefieres
que la discrepancia viva solo aquí?

**P7 — La desviación de la ventana de gracia (§4.3).** ADR-0006 §6 dice
"devuelve el mismo par ya emitido"; hacerlo literalmente obliga a guardar
tokens en claro y se rompe con más de un proceso. Propongo devolver un par
nuevo, con el mismo efecto de seguridad. ¿Lo confirmas, y anoto la precisión en
ADR-0006 §6?
