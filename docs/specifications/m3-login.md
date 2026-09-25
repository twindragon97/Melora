# M3 — Login: especificación operativa

Milestone **M3** de `docs/implementation-plan.md` §6: la segunda vertical slice.
Deriva de **ADR-0006 §1, §2, §4, §5, §7 y §11**, **ADR-0011 §1, §2 y §6**,
**ADR-0004 §7 y §7.1** y **ADR-0016 §8**; no decide nada que esos ADR ya
decidan, solo fija los valores concretos, los nombres y el reparto de trabajo.
Cuando una decisión es de esta especificación y no de un ADR, se dice
explícitamente y se justifica.

Estado: **propuesta** (2026-09-25). Requiere el APROBADO del owner antes de
empezar, como todo milestone posterior a M0.

---

## 0. La ambigüedad de alcance, resuelta primero

El plan pone **M3 = Login** y **M5 = "Bootstrap, permisos y roles"**, pero
`TEST M3-01` (§9 del plan) exige como precondición "usuario `test_user`
creado" sin decir cómo llega a existir. Sin usuarios no hay login.

### 0.1 Qué dice ADR-0006

ADR-0006 **§7** contiene dos cosas bajo un mismo título, y son separables:

- **Invitaciones** — tabla propia, secreto de 128 bits, rol inicial acotado por
  los permisos del creador, revocación, consumo atómico. Depende del catálogo
  de permisos (§1) y de las reglas de objetivo (§2).
- **Bootstrap del Owner** — al arrancar, bajo advisory lock (clave 2 del
  registro canónico), si no hay Owner activo se leen y validan
  `MELORA_OWNER_USERNAME`, `MELORA_OWNER_EMAIL`, `MELORA_OWNER_PASSWORD`, se
  crea el Owner con Argon2id y se audita; si hay Owner activo, las variables se
  **ignoran** y se registra en el log; si no hay Owner y faltan las variables,
  el servidor **falla al arrancar**. Deliberadamente no existe un endpoint
  público de configuración inicial.

El bootstrap **no depende** del catálogo de permisos, ni de las invitaciones,
ni de la evaluación de roles. Lo que necesita es: una tabla de usuarios con
`role` y `status`, el índice único parcial de un solo Owner activo (§2), y
Argon2id (§4). Nada más. ADR-0006 no lo asigna a ningún milestone —los ADR no
hablan de milestones—, así que no hay contradicción que resolver con él:
**la lectura del owner se valida**.

### 0.2 Qué significa "Bootstrap" en M5

Lectura de esta especificación: el "Bootstrap" del título de M5 es
**`GET /api/v1/me/bootstrap`** (ADR-0011 §5), el endpoint autenticado que
devuelve `user`, `permissions[]`, `permissions_version`, `server_features[]`,
`server_settings`, `personalization` y `linked_accounts[]`. Encaja con sus dos
compañeros de título —permisos y roles— y es lo que el cliente necesita para
dibujarse entero. El bootstrap del Owner no aparece en ningún otro milestone
del plan, ni siquiera en M24a (que es administración de usuarios, invitaciones
y roles, es decir, lo que ocurre **después** de que la instancia tenga dueño).

Si el owner quiso decir lo contrario, es la **pregunta P1** del §9.

### 0.3 Decisión de alcance

**M3 incluye el bootstrap del Owner de ADR-0006 §7**, con el mínimo
imprescindible para que exista un usuario: tabla de usuarios, tabla de
sesiones, Argon2id y la fase de arranque. **M3 no incluye** invitaciones,
registro, catálogo de permisos, paquetes de rol, concesiones individuales ni
`permissions_version`: eso es M5 y M24a.

Motivo: la alternativa —sembrar un usuario con un script, una migración de
datos o una ruta temporal— es andamiaje, y este proyecto acaba de retirar el
de M0 por eso mismo. Además, un endpoint o un seeder de "primer usuario" es un
patrón conocido de toma de control de instancias recién publicadas, que
ADR-0006 §7 punto 3 rechaza explícitamente. El bootstrap desde `.env` es el
mecanismo **definitivo**, no uno provisional: escribirlo ahora no es trabajo
que M5 vaya a rehacer.

Consecuencia directa, que hay que asumir sin maquillarla: en M3 la instancia
tiene **exactamente un usuario**, el Owner. El `test_user` de `TEST M3-01`
**es el Owner creado desde `.env`**. No hay forma de crear un segundo usuario
hasta M24a, así que el aislamiento multiusuario no se puede probar en M3.

Lo que **sí** se lleva M3 del §7 y **no puede** cumplir todavía: el bootstrap
"se audita", y D-88 exige emisión atómica al Security Reconciliation Journal.
Auditoría, tombstones y journal son **M5b**. En M3 se sustituyen por una línea
de log estructurada (§4.4) y queda anotado como limitación (§8.3), porque esas
entradas **no se pueden rellenar hacia atrás**: una instancia arrancada antes
de M5b nunca tendrá la entrada de auditoría de la creación de su Owner.

---

## 1. Qué es M3

Que MeloraClient deje de comparar la contraseña contra una constante del propio
cliente y que sea el servidor quien decida quién entra.

Hoy `SessionController.signIn` compara `username`/`password` contra
`mock_users.mockUsername` y `mock_users.mockPassword`, y `LoginScreen`
simula el trabajo con `Future.delayed(AppSpacing.loginSubmitSimulatedDelay)`.
Ese es el andamiaje que M3 retira. La pantalla aprobada en M0 —chip de servidor,
"Welcome back", usuario, contraseña con "Show", casilla "Remember this device",
"Sign in", pie con el servidor y "Change"— **no cambia**: cambia quién resuelve
el "Sign in".

**Dentro:**

- Bootstrap del Owner desde `.env` (ADR-0006 §7), en la fase de preparación.
- Las dos primeras tablas reales del producto: `app_user` y `session`.
- Hash de contraseñas con Argon2id (ADR-0006 §4), con sus parámetros, su
  mínimo duro y su límite de concurrencia.
- `POST /api/v1/auth/login`: contrato completo, límites de petición, códigos
  de error estables y **no divulgación** (§3.4).
- Emisión del access token opaco y creación de la fila de sesión.
- Cliente: repositorio de autenticación sobre la capa de ADR-0016, la pantalla
  de login contra el servidor real, y el token **solo en memoria**.
- Pruebas de servidor, de cliente y una de integración real entre ambos.

**Fuera, y no es un fallo:**

- **M4** — refresh rotatorio y detección de reutilización, efecto real de
  "Remember this device", logout, lista y cierre de sesiones, interceptor de
  sesión del cliente (ADR-0016 §8), validación del Bearer en el servidor y
  caché de sesiones con `LISTEN/NOTIFY` (ADR-0006 §5).
- **M5** — `GET /api/v1/me/bootstrap`, `permissions[]`, `permissions_version`,
  paquetes de rol, evaluación de permisos y reglas de objetivo (ADR-0006 §1 y
  §2, salvo el índice único de un solo Owner activo, que es de esquema y entra
  aquí).
- **M5b** — auditoría, tombstones, seudonimización y Security Reconciliation
  Journal.
- **M24a** — invitaciones, registro, administración de usuarios, desactivar,
  eliminar, transferencia de Owner.
- Reautenticación (`POST /auth/reauth`), cambio de contraseña, recuperación de
  acceso, segundo factor, tickets de media.

---

## 2. Contraseñas

### 2.1 Algoritmo y parámetros: ya decididos

**ADR-0006 §4 ya lo decidió** y esta especificación no lo reabre: **Argon2id**,
con la cadena PHC completa guardada en la propia columna
(`$argon2id$v=19$m=65536,t=3,p=1$…`).

| Parámetro | Valor de arranque | Origen |
|---|---|---|
| `m` (memoria) | 65536 KiB (64 MiB) | ADR-0006 §4 |
| `t` (iteraciones) | 3 | ADR-0006 §4 |
| `p` (paralelismo) | 1 | ADR-0006 §4 |
| Salt | 16 bytes aleatorios por usuario, generados por la librería | ADR-0006 §4 |
| Salida | 32 bytes | ADR-0006 §4 |
| Pepper | **ninguno** en v1 | ADR-0006 §4 |

Reglas que M3 implementa, todas de ADR-0006 §4:

- **Rehash en línea**: si al validar un login la cadena PHC no coincide con los
  parámetros vigentes, se recalcula y se guarda **en el mismo login correcto**.
- **Parámetros configurables por instancia**, con **mínimo duro** por debajo del
  cual el servidor **se niega a arrancar**.
- **Política de contraseña**: longitud mínima 10, máxima 256, sin reglas de
  composición, con lista de denegación de contraseñas triviales. En M3 la única
  contraseña que se fija es la del Owner desde `.env`, así que la política se
  aplica **en la validación del bootstrap**; la validación en el momento de
  cambiarla o de registrarse llega con su milestone.
- **Coste de verificación equivalente** para usuario inexistente y contraseña
  incorrecta (§3.4).

Decisiones de esta especificación, porque el ADR no baja a este detalle:

| Punto | Valor | Motivo |
|---|---|---|
| Variables de configuración | `MELORA_PASSWORD_ARGON2_MEMORY_KIB`, `MELORA_PASSWORD_ARGON2_TIME_COST`, `MELORA_PASSWORD_ARGON2_PARALLELISM` | Nombres coherentes con el prefijo `MELORA_` de `platform/config.py` |
| Mínimo duro | `m ≥ 19456` KiB, `t ≥ 2`, `p ≥ 1` | Es el mínimo vigente de OWASP para Argon2id. Por debajo, `ConfigurationError` en el arranque y el proceso termina con código distinto de cero, como ya hace la fase de preparación |
| Lista de denegación | Fichero de texto en el repositorio con las contraseñas triviales más comunes, comparación sobre la forma normalizada en minúsculas | Sin dependencia nueva y revisable en diff. Tamaño acotado (orden de miles de entradas, no millones): el objetivo es atrapar `password123`, no sustituir a un gestor de contraseñas |
| Concurrencia de verificación | Semáforo con `MELORA_PASSWORD_HASH_MAX_CONCURRENCY`, por defecto **2** | ADR-0006 lo pide en sus consecuencias ("hay que acotar la concurrencia de verificación"): 64 MiB por verificación en un mini-PC o un NAS no admite N simultáneas. Con 2, el pico de memoria por hashing está acotado a 128 MiB |
| Ejecución | En hilo aparte (`anyio.to_thread` / `run_in_executor`), nunca en el bucle de eventos | Una verificación de 200–500 ms en el bucle bloquea **todas** las peticiones del proceso, incluido el handshake |

### 2.2 ¿Hace falta un ADR nuevo?

**No.** La decisión de algoritmo y parámetros es de ADR-0006 §4, y la
dependencia ya está autorizada: **ADR-0010 §3.5** ("Línea base de
dependencias") incluye la fila `Hash de contraseñas | enlace con libargon2 |
Apache-2.0 / CC0 | ADR-0006 §4 exige implementación nativa`. Elegir
`argon2-cffi` —el enlace mantenido de libargon2 para Python, que trae ruedas
nativas y licencia MIT sobre libargon2 Apache-2.0/CC0— es aplicar esa línea
base, no ampliarla.

Si el owner considera que la elección concreta del enlace merece registro
propio, el siguiente número libre es **ADR-0017**, y decidiría **solo** eso:
qué enlace de libargon2 se usa y por qué (`argon2-cffi` frente a una
implementación pura en Python, que ADR-0006 §4 ya prohíbe, o frente a
`passlib`, que es una capa de compatibilidad más sobre lo mismo). No decidiría
el algoritmo ni los parámetros, que están cerrados.

---

## 3. El endpoint

`POST /api/v1/auth/login` — **público** (ADR-0011 §6, lista cerrada; hay que
declararlo en `interfaces/http/public_endpoints.py` para que la prueba de
arquitectura AT-4 lo acepte, igual que se hizo con el handshake). Es el
**segundo y último** endpoint público que M3 toca: no se añade ninguno más.

### 3.1 Cuerpo de la petición

```json
{
  "username": "test_user",
  "password": "…",
  "remember_device": true,
  "device_name": "Pixel 7",
  "platform": "android"
}
```

| Campo | Obligatorio | Reglas |
|---|---|---|
| `username` | sí | Cadena, 1–64 caracteres tras recortar espacios. Se compara **sin distinguir mayúsculas** (§5.1). Un valor fuera de rango es `422`, no un intento fallido: es un error de forma, no de credenciales |
| `password` | sí | Cadena, 1–256 caracteres. **Nunca** se recorta ni se normaliza: un espacio final forma parte de la contraseña. Longitud > 256 ⇒ `422`, para no pagar un Argon2id por una entrada absurda |
| `remember_device` | no, por defecto `false` | Booleano. En M3 se **persiste** en la sesión pero **no tiene efecto**: su efecto (TTL del refresh y persistencia en el cliente) es de M4, ADR-0006 §6 |
| `device_name` | no | Cadena, hasta 64 caracteres. Si falta o queda vacía tras recortar, el servidor guarda `"Unknown device"`. No se deriva del `User-Agent` ni de la IP |
| `platform` | no | Cadena corta. Se normaliza contra el conjunto cerrado `android · ios · windows · macos · linux · unknown`; **cualquier otro valor se guarda como `unknown`, no se rechaza**, porque rechazarlo convertiría un cliente en una plataforma nueva en un cliente roto, y ADR-0011 §1 exige evolución aditiva |

**Solo `username` identifica.** El email se guarda (lo exige el bootstrap de
D-06) pero **no** sirve para iniciar sesión en M3: la pantalla aprobada rotula
el campo "Username" y admitir dos identificadores duplicaría la superficie de
enumeración sin que ninguna pantalla lo pida. Es decisión de esta
especificación; ver **P3** del §9.

**Nada de `Idempotency-Key`.** ADR-0011 §4 la exige en los `POST` que crean
entidades sin clave natural; un login repetido debe crear una sesión nueva, no
devolver la anterior.

### 3.2 Respuesta `200`

```json
{
  "access_token": "…",
  "token_type": "Bearer",
  "expires_in": 900,
  "session_id": "0f1c2d3e-…",
  "user": {
    "id": "9a8b7c6d-…",
    "username": "test_user",
    "display_name": "test_user"
  }
}
```

| Campo | Contenido |
|---|---|
| `access_token` | Cadena opaca de **256 bits de entropía** de un CSPRNG, codificada en base64url sin relleno (43 caracteres). ADR-0006 §5. El servidor persiste **solo su SHA-256** |
| `token_type` | Constante `"Bearer"`. Redundante hoy y barato: es lo que hace que el cliente componga la cabecera sin conocimiento previo |
| `expires_in` | Segundos de vida del access token. **900** (15 min, ADR-0006 §5), configurable con `MELORA_ACCESS_TOKEN_TTL_SECONDS` |
| `session_id` | UUID de la fila de sesión. El cliente lo necesita en M4 para reconocer su propia sesión en la lista de dispositivos; darlo ya evita que M4 tenga que cambiar la respuesta |
| `user.id` | UUID opaco (ADR-0011 §1) |
| `user.username` | Tal como está almacenado, con su capitalización original |
| `user.display_name` | Nombre visible. En M3 es igual al `username` (§5.1) |

Lo que **no** lleva la respuesta, a propósito:

- **`refresh_token`**. El ciclo de rotación, familias, estados
  `active/rotated/revoked`, detección de reutilización y ventana de gracia es
  **M4** (ADR-0006 §6). Emitir hoy un refresh token que ningún endpoint puede
  canjear sería exactamente el mecanismo que M4 tendría que rehacer. Añadir
  `refresh_token` y `refresh_expires_in` en M4 es un **cambio aditivo**, que
  ADR-0011 §5 permite dentro de la misma mayor.
- **`role`, `permissions[]` o cualquier derivado**. ADR-0006 §1 regla 4 y D-87:
  los permisos del usuario viajan en `permissions[]` de `/me/bootstrap`, que es
  M5. Inventar aquí un canal paralelo sería crear el campo `capabilities[]` que
  D-87 prohíbe explícitamente.
- **`email`**. No hace falta para dibujar ninguna pantalla de M3 y es dato
  personal: no se expone porque sí.
- **Cualquier señal sobre otros usuarios o sobre la instancia**. D-23.

Cabeceras de respuesta: las de siempre (`X-Request-Id`, `Cache-Control:
private`, `RateLimit-*` por ser ruta limitada), más **`Cache-Control: no-store`
en esta ruta concreta**, que sustituye al `private` por defecto: el cuerpo
contiene una credencial y no debe quedar en ninguna caché, tampoco en la
privada del cliente. Es decisión de esta especificación; ADR-0011 §1 fija
`private` como **valor por defecto**, no como prohibición de endurecerlo.

### 3.3 Errores

`application/problem+json` (RFC 9457) con la forma de ADR-0011 §2. **`code` es
el contrato**; `detail` es texto neutro de diagnóstico que el cliente no
muestra tal cual.

| Situación | HTTP | `code` | Notas |
|---|---|---|---|
| Credenciales incorrectas, usuario inexistente, usuario no activo | `401` | `auth.invalid_credentials` | **Una sola respuesta para los tres casos** (§3.4) |
| Exceso de peticiones por IP | `429` | `rate_limited` | Con `Retry-After` y `RateLimit-*` |
| Cuerpo mal formado, campo ausente, tipo incorrecto, longitud fuera de rango | `422` | `validation_error` | Lo que ya produce FastAPI y el manejador de errores de M2 |
| Cliente por debajo de `minimum_client_version` | `426` | `client.too_old` | La puerta de versión de M2 **estrena aquí su primera ruta de producción**: hasta ahora solo se probaba con una ruta montada en los tests |
| Base de datos no disponible | `503` | `unavailable` | Con `Retry-After`. Un login no puede resolverse sin base de datos, y devolver `401` sería mentir sobre la credencial |

**Prohibido** en cualquier campo del `problem+json`: el `username` enviado, el
`user_id`, si la cuenta existe, si está desactivada, cuántos intentos quedan y,
por supuesto, cualquier material de credencial. El filtro de redacción del
módulo Platform (ADR-0006 §10) se aplica también aquí.

### 3.4 Lo que el login no debe filtrar — requisito verificable

**R1 — Cuerpo idéntico.** Usuario inexistente, contraseña incorrecta y usuario
con `status != 'active'` producen **byte por byte** la misma respuesta salvo
`request_id`: mismo `status`, mismo `code`, mismo `title`, mismo `detail`.
*Verificación:* prueba automática que hace las tres peticiones y compara los
cuerpos tras retirar `request_id`.

**R2 — Cabeceras idénticas.** El mismo conjunto de cabeceras y los mismos
valores en los tres casos (salvo `X-Request-Id` y los contadores
`RateLimit-*`, que dependen del uso, no del resultado). *Verificación:* la
misma prueba compara los nombres de cabecera y los valores relevantes.

**R3 — Coste de verificación equivalente.** Cuando el usuario no existe, el
servidor **verifica igualmente** la contraseña recibida contra una cadena PHC
de referencia, generada al arrancar con los parámetros vigentes a partir de un
valor aleatorio, y descarta el resultado. Nunca se devuelve antes de tiempo ni
se salta el hashing. La comparación del resultado es en tiempo constante
(ADR-0006 §4).

**R4 — Tiempo indistinguible, medido.** *Verificación:* prueba automática con
**30 muestras** de "usuario inexistente" y **30** de "contraseña incorrecta",
intercaladas, sobre la misma instancia. Criterio: la diferencia entre medianas
es **≤ 50 ms en valor absoluto** y **≤ 10 % de la mediana menor**. Se compara
la **mediana** y no la media porque un `stop-the-world` del recolector o una
planificación desafortunada del sistema operativo desplaza la media con una
sola muestra. Se acepta el riesgo de intermitencia en máquinas cargadas: si la
prueba resulta inestable en CI, se sube el número de muestras, **nunca** se
relaja el criterio ni se marca como omitible.

**R5 — El retardo progresivo no distingue.** El contador por cuenta se lleva
sobre el **identificador enviado**, exista o no (§3.5). Si solo contara los
intentos contra cuentas reales, el propio retardo sería un oráculo de
existencia y R4 se rompería por la puerta de atrás.

**R6 — No se filtra por otra vía.** El log del servidor puede registrar el
resultado (`invalid_credentials`) y el `username` enviado —es útil y es la
superficie del operador, no la del atacante—, pero **nunca** la contraseña, el
access token, ni la cadena PHC. Ninguna cabecera, ninguna métrica y ningún
código de error distinto revelan la existencia de la cuenta.

**Trade-off asumido y explícito:** una cuenta desactivada recibe "usuario o
contraseña incorrectos". Es peor experiencia para quien no sabe que lo han
desactivado, y es la única respuesta que no convierte el login en un
enumerador de cuentas. En una instancia autohospedada el administrador está a
un mensaje de distancia. Ver **P2** del §9.

### 3.5 Límites de petición

Los fija **ADR-0011 §6**: `5/min por IP` **y** `10/h por cuenta, con retardo
progresivo`. Cómo se concretan:

**Por IP — 5/min, bloqueo duro.** Mismo mecanismo que el handshake de M2:
contador en memoria del proceso, IP tomada de la conexión (**no** se lee
`X-Forwarded-For`), y al superarlo `429` con `code: rate_limited`,
`Retry-After` y `RateLimit-*`. Cuenta **todas** las peticiones, correctas o
no: un límite que solo contara fallos permitiría barrer contraseñas
alternando con logins válidos.

**Por cuenta — 10 fallos/hora, retardo progresivo, sin bloqueo.** ADR-0006 §11
es explícito en que un bloqueo duro por cuenta sería una denegación de servicio
**contra el usuario**: cualquiera que conozca un nombre de usuario podría
dejarlo fuera. Concreción de esta especificación:

| Punto | Valor |
|---|---|
| Qué se cuenta | **Solo intentos fallidos**, en ventana deslizante de 1 h |
| Clave del contador | `lower(trim(username))` **enviado**, exista o no la cuenta (R5) |
| Umbral | A partir del fallo número **11** |
| Retardo | `min(0,5 s × 2^(k−11), 10 s)`, donde `k` es el número de fallos en la ventana. Fallo 11 → 0,5 s; 12 → 1 s; 13 → 2 s; 15 → 8 s; 16 en adelante → 10 s |
| Reinicio | Un login correcto **borra** el contador de esa cuenta |
| Respuesta | Sigue siendo `401 auth.invalid_credentials`: el retardo es lo único que cambia. **Nunca** `429` por cuenta, porque distinguiría una cuenta muy atacada de una tranquila |
| Memoria | Mapa acotado con expulsión LRU, máximo **10 000** claves y purga de entradas caducadas. Sin el tope, un atacante llena la memoria del proceso enviando nombres de usuario distintos |

El retardo se aplica **después** de la verificación y **antes** de responder,
con `asyncio.sleep`, sin ocupar el semáforo de Argon2id ni un hilo: si retuviera
un permiso del semáforo, 2 atacantes bastarían para congelar los logins
legítimos.

Ambos contadores viven en la memoria del proceso, con la misma limitación
documentada en M2 (§8.5).

---

## 4. El arranque: bootstrap del Owner

### 4.1 Dónde encaja

En la **fase de preparación** de `melora api` (`entrypoints/api_entrypoint.py`,
ADR-0010 §3.3.1), **después** de aplicar las migraciones y **antes** de lanzar
Uvicorn. El fichero actual dice literalmente que los pasos 2–5 "no existen
todavía"; M3 añade el bootstrap y actualiza ese docstring.

Orden exacto dentro de `run()`:

1. Conectar como `melora_owner`, advisory lock clave 1, migrar, liberar,
   **descartar las credenciales de `melora_owner`** (ya implementado).
2. **Bootstrap del Owner** con el rol **`melora_app`** (ADR-0004 §7.1 se lo
   asigna explícitamente: "`api` en servicio, la reconciliación de restauración
   y **el bootstrap del Owner**"), bajo `pg_advisory_xact_lock(2, 0)` (clave 2
   del registro canónico, "exclusión de procesos `api`", origen ADR-0006 §7).
3. Lanzar Uvicorn.

La compuerta de restauración (D-86, fases 3–5) no existe todavía y sigue sin
existir tras M3: es M25, con sus bases en M5b.

### 4.2 Algoritmo

Dentro de la transacción con el lock tomado:

1. `SELECT` de un usuario con `role = 'owner'`, **activo o no** (revisión de
   código y auditoría de seguridad de M3, A2: la invariante de ADR-0006 §2 es
   "como máximo un Owner", no "como máximo un Owner activo". Filtrar por
   `status = 'active'` dejaba crear un segundo Owner activo si el único
   existente estaba `disabled`, y el índice único parcial que lo impone en
   base de datos —`ux_app_user_single_owner`, migración `0003`— tampoco
   filtra por `status`).
2. **Si existe:** no se toca nada. Se registra una línea de log informativa si
   hay alguna variable `MELORA_OWNER_*` presente, diciendo que **se han
   ignorado** (ADR-0006 §7 punto 1: cambiar el `.env` y reiniciar no altera al
   Owner ni restablece su contraseña). El valor de la contraseña **no** aparece
   en ese log, ni siquiera truncado.
3. **Si no existe:** se leen y validan las variables. Si falta alguna o alguna
   es inválida, el proceso **falla al arrancar** con un mensaje que dice qué
   falta y por qué (`ConfigurationError`, código de salida distinto de cero,
   **el puerto no se abre**). Si son válidas, se crea el Owner y se registra
   el aviso de retirar la contraseña del `.env` (ADR-0006 §7 punto 4).

### 4.3 Variables y validación

| Variable | Obligatoria | Validación |
|---|---|---|
| `MELORA_OWNER_USERNAME` | sí | 1–64 caracteres tras recortar; solo letras, dígitos, `.`, `_` y `-`; no puede ser solo dígitos ni contener espacios |
| `MELORA_OWNER_EMAIL` | sí | Presencia de exactamente una `@` con parte local y dominio no vacíos, ≤ 254 caracteres. Validación deliberadamente laxa: sin SMTP en v1 (D-75), el email no se verifica ni se usa, y una expresión regular "de correo válido" solo genera falsos rechazos |
| `MELORA_OWNER_PASSWORD` | sí | Política de ADR-0006 §4: 10–256 caracteres, sin reglas de composición, rechazada si está en la lista de denegación |
| `MELORA_OWNER_USERNAME_FILE`, `…_EMAIL_FILE`, `…_PASSWORD_FILE` | alternativa | ADR-0006 §7 admite la variante `…_FILE` para secretos de fichero. Se lee el contenido y se recorta el salto de línea final. Definir a la vez la variable y su `…_FILE` es un error de configuración, no una precedencia silenciosa |

Estas variables se añaden a `.env.example` **documentadas**. El plan (§10 de
`implementation-plan.md`) avisa de que un `.env.example` sin verificar bloquea
su inclusión en Git: ver **P7** del §9.

`display_name` del Owner = su `username`. **No** se añade una variable
`MELORA_OWNER_DISPLAY_NAME`: ADR-0006 §7 enumera tres variables y no cuatro, y
editar el perfil es `profile.manage.own`, de otro milestone.

### 4.4 Lo que no se puede auditar todavía

ADR-0006 §7 dice "se crea el Owner con Argon2id **y se audita**", y §13.1
incluye el bootstrap entre lo que se audita como mínimo. La tabla
`audit_event`, sus disparadores de solo-inserción y el journal de D-88 son
**M5b**. En M3:

- Se emite una línea de log **estructurada** con nivel `INFO`, acción
  `users.bootstrap.owner_created`, el `user_id` creado y el instante. Sin
  contraseña, sin hash, sin email.
- El log **no es auditoría**: no es append-only, no tiene retención propia, no
  sobrevive a la rotación de ficheros y no es legible por `audit.read`.
- **No se puede rellenar hacia atrás.** Una instancia arrancada en M3 y
  actualizada a M5b no tendrá la entrada de auditoría de la creación de su
  Owner. M5b debe decidir si escribe una entrada `system` de "auditoría
  iniciada" que deje constancia del hueco, en vez de fingir que la entrada
  existía. Queda como limitación (§8.3), no como deuda silenciosa.

---

## 5. Las primeras tablas reales

Migración **`0002_identity`** (`down_revision = "0001_initial_extensions"`),
aplicada por el rol `melora_owner` bajo la clave 1, como ya hace la única
migración existente. **La migración concede sus propios permisos** al final de
su `upgrade()`, con el patrón ya escrito en `data/migrate.py`: nombre de rol
tomado de la configuración y **validado** contra `_VALID_ROLE_NAME` antes de
interpolarlo en el `GRANT`, porque ese SQL se ejecuta como propietario del
esquema.

### 5.1 `app_user`

Se llama `app_user` y no `user` porque `user` es palabra reservada en SQL y
obliga a entrecomillar en cada consulta.

| Columna | Tipo | Reglas |
|---|---|---|
| `id` | `uuid` PK | UUID v4 **generado por la aplicación** (ADR-0011 §1: identificadores opacos). No se usa `gen_random_uuid()` para no añadir `pgcrypto`: las extensiones habilitadas son `pg_trgm` y `unaccent` |
| `username` | `text NOT NULL` | Capitalización original preservada |
| `email` | `text NOT NULL` | |
| `display_name` | `text NOT NULL` | |
| `password_hash` | `text NOT NULL` | Cadena PHC completa: incluye algoritmo, versión, parámetros y salt. **Nunca** se expone por la API ni se registra en logs |
| `role` | `text NOT NULL` | `CHECK (role IN ('owner','admin','listener'))` |
| `status` | `text NOT NULL DEFAULT 'active'` | `CHECK (status IN ('active','disabled'))` |
| `created_at` | `timestamptz NOT NULL` | |
| `updated_at` | `timestamptz NOT NULL` | |

Índices:

- `ux_app_user_username` — `UNIQUE (lower(username))`. Índice **funcional**, no
  `citext`: evita una extensión más y hace que la unicidad y la búsqueda del
  login usen exactamente la misma comparación.
- `ux_app_user_email` — `UNIQUE (lower(email))`.
- `ux_app_user_single_active_owner` — `UNIQUE (role) WHERE role = 'owner' AND
  status = 'active'`. Es la invariante "exactamente un Owner activo" de
  ADR-0006 §2 **como restricción de base de datos, no como comprobación de
  código**. Con `role` como clave y todas las filas del índice teniendo
  `role = 'owner'`, admite como máximo una.

Sobre `role` y `status`: **son columnas, no un sistema de roles.** M3 las crea
porque el índice anterior las necesita y porque el bootstrap tiene que escribir
`owner`. Nada en M3 autoriza por ellas, ni las lee para decidir, ni las expone.
Los paquetes de rol, las concesiones individuales, `permissions_version` y la
función `canActOn` son M5.

Las columnas que ADR-0006 exige y M3 **no** crea, porque nada las usaría:
`CREDENTIAL_RESET_REQUIRED` (D-88, llega con M25), concesiones y revocaciones
individuales de permisos (M5), vinculación de Last.fm (M21). Añadirlas después
es `ALTER TABLE` en una migración nueva, que es el procedimiento normal.
`status` sí se crea desde el principio porque el login tiene que rechazar a un
usuario no activo (§3.4) y porque el índice del Owner único la necesita.

### 5.2 `session`

| Columna | Tipo | Reglas |
|---|---|---|
| `id` | `uuid` PK | |
| `user_id` | `uuid NOT NULL REFERENCES app_user(id) ON DELETE CASCADE` | ADR-0006 §3: eliminar un usuario borra sus sesiones |
| `access_token_hash` | `bytea NOT NULL UNIQUE` | SHA-256 (32 bytes) del token opaco. **El token en claro no se guarda en ningún sitio** |
| `access_token_expires_at` | `timestamptz NOT NULL` | |
| `device_name` | `text NOT NULL` | |
| `platform` | `text NOT NULL` | |
| `remember_device` | `boolean NOT NULL` | Se guarda en M3, surte efecto en M4 |
| `created_at` | `timestamptz NOT NULL` | |
| `last_seen_at` | `timestamptz NOT NULL` | En M3 se escribe al crear y no se vuelve a tocar: nada consulta el token todavía |
| `revoked_at` | `timestamptz NULL` | Columna creada, sin escritor hasta M4 |
| `revoke_reason` | `text NULL` | Ídem |
| `reauth_at` | `timestamptz NULL` | Ídem (ADR-0006 §8) |

Índices: `ix_session_user_id` sobre `user_id` (ADR-0004 §7 lo exige en **toda**
tabla por usuario) y el único de `access_token_hash`, que es además el índice
por el que M4 buscará.

**No hay IP ni geolocalización, ni derivadas.** D-28 lo prohíbe y no es un
descuido que M4 vaya a corregir.

**Un solo access token por sesión, como columna y no como tabla aparte.** Con
la rotación de M4, un refresh correcto emite un par nuevo y la ventana de
gracia devuelve **el mismo par ya emitido** (ADR-0006 §6), así que en ningún
momento hacen falta dos access tokens vivos de la misma sesión. Si M4
demostrara que los necesita solapados, añade su tabla entonces: sería
aditivo, no un rehacer.

`revoked_at`, `revoke_reason` y `reauth_at` se crean ahora aunque nada las
escriba, y esto es una excepción consciente a "nada especulativo": las tres
están **literalmente enumeradas** en la fila de `session` de ADR-0006 §5, y una
tabla que contradice su ADR el día que nace es peor que tres columnas nulas.

### 5.3 Registro de tablas por usuario

ADR-0004 §7 exige un **registro único en el esquema** de las tablas con
`user_id`, que usan tres consumidores (prueba de aislamiento de D-03, prueba de
borrado de D-24, verificación de la reconciliación), y que **una tabla por
usuario que no esté en el registro haga fallar la build**.

Ese registro no existe todavía en `MeloraServer/src/melora/data/`: hasta M3 no
había ninguna tabla que registrar. M3 lo crea en su forma mínima —un módulo con
la correspondencia tabla → columna de `user_id`, más una prueba que compara ese
registro con las tablas reales del esquema y falla si alguna tiene `user_id` y
no está declarada— y registra `session`. `app_user` **no** entra: es la tabla de
identidad, no una tabla *de* un usuario, igual que `user_tombstone` no entra por
no tener `user_id`.

### 5.4 Permisos concedidos por la migración

```
GRANT SELECT, INSERT, UPDATE, DELETE ON app_user, session TO "<melora_app>";
```

- **Nada para `melora_worker`**: ADR-0004 §7.1 le prohíbe el acceso a las
  tablas privadas, y no hay trabajo de fondo en M3.
- **Sin `TRUNCATE`, sin `TRIGGER`, sin `ALTER`** para `melora_app`, coherente
  con §7.1.
- `melora_owner` es propietario por construcción, sin concesión explícita.
- Una prueba comprueba, contra una base real, que `melora_app` puede hacer el
  DML necesario y **no** puede hacer `ALTER TABLE app_user`. Sin esa prueba, la
  separación de roles es una afirmación del documento y no una propiedad del
  sistema.

---

## 6. El cliente

### 6.1 Lo que se añade

- `data/api/login_request.dart` y `data/api/login_response.dart` — parseo
  manual (ADR-0016 punto 9: sin generación de código), tolerante a campos
  desconocidos (ADR-0011 §1).
- `data/api/auth_repository.dart` — `AuthRepository.login(...)` sobre el
  `ApiClient` de M2. Traduce HTTP y `problem+json` a un resultado de dominio y
  **no contiene lógica de negocio** (ADR-0016).
- `domain/auth_tokens.dart` — el access token, su caducidad y el `session_id`.
  Con `toString()` **redactado**: un `print` de estado o un volcado en una
  excepción no debe entregar la credencial.

Resultado de dominio, cerrado:

| Resultado | Origen |
|---|---|
| `LoginSuccess(user, tokens)` | `200` |
| `LoginInvalidCredentials` | `401 auth.invalid_credentials` |
| `LoginRateLimited(retryAfter)` | `429 rate_limited` |
| `LoginClientTooOld(minimumVersion)` | `426 client.too_old` |
| `LoginServerError` | `5xx`, `problem+json` ilegible, cuerpo `200` que no encaja con el contrato |
| `LoginUnreachable` | Sin resolución, sin conexión, TLS inválido, timeout |

El cliente decide por **`code`**, nunca por `detail`, y localiza el texto desde
`AppStrings` (ADR-0011 §2).

### 6.2 Qué hace la pantalla aprobada

La pantalla **no se rediseña**. Cambia solo lo que hay detrás del botón:

| Paso | Comportamiento |
|---|---|
| Campos vacíos | Igual que hoy: validación local, `AppStrings.loginUsernameRequired` / `loginPasswordRequired`, **sin** llamar al servidor |
| "Sign in" | `_isSubmitting = true` (el `PrimaryButton` ya tiene estado de carga) y llamada real. **Se retira `AppSpacing.loginSubmitSimulatedDelay`**: la espera ahora es la de la red |
| Reentrada | Mientras `_isSubmitting` sea `true`, el botón ignora nuevas pulsaciones. Sin esto, un doble toque consume dos de los cinco intentos por minuto |
| Éxito | `phase = authenticated`, usuario del servidor, y el `WidgetsBinding` que ya existe navega a `Routes.home` |
| Credenciales incorrectas | Sigue en `authRequired`; `errorMessage` = texto localizado de `auth.invalid_credentials`; **el campo de contraseña se vacía y conserva el foco**; el de usuario se mantiene |
| Rate limited | Sigue en `authRequired`; mensaje "demasiados intentos, inténtalo en N segundos" con el `Retry-After` |
| `client.too_old` | `phase = incompatible` → la pantalla bloqueante de actualización de M2, sin más |
| Servidor inalcanzable o `5xx` | **Sigue en `authRequired`** con un mensaje de error, **no** pasa a `serverError` |

La última fila es decisión de esta especificación y merece justificación: M2
manda a `serverError` cuando el handshake falla, pero allí el usuario todavía
no había escrito nada. Aquí, mandarlo a `serverError` lo saca de la pantalla de
login y le borra lo escrito por un corte de red de dos segundos. La pantalla
aprobada ya tiene un hueco de error bajo los campos, así que el estado cabe sin
inventar UI. El coste asumido: el chip verde "Online" sigue diciendo *Online*
mientras el servidor no responde, hasta que el usuario use "Change" y se
repita el handshake.

**"Remember this device"** se envía tal cual al servidor y se guarda en la
sesión, pero en M3 **no tiene ningún efecto observable**: no hay nada que
persistir porque no hay refresh token. La casilla no se oculta ni se
deshabilita —la pantalla está aprobada—, y la limitación se anota en §8.1 y en
el Owner Test Package, para que el owner no la pruebe esperando que el arranque
siguiente recuerde la sesión.

### 6.3 Dónde se guarda lo que devuelve el servidor

**En memoria del proceso, en `SessionController`, y en ningún otro sitio.**

- **No** se escribe en disco, ni en `SharedPreferences`, ni en el
  almacenamiento seguro del sistema. ADR-0006 §6 reserva el almacenamiento
  seguro para el **refresh token** con "Remember this device" marcado, y el
  refresh token es de M4. Persistir un access token de 15 minutos es todo
  riesgo y ninguna ventaja.
- Por tanto **M3 no introduce ninguna dependencia de almacenamiento seguro**.
  Esa decisión, con su ADR si hace falta, es de M4.
- **No** se implementa el interceptor de sesión: ADR-0016 punto 8 lo sitúa en
  M4 y prohíbe escribirlo "preparado". El token viaja en el estado y espera.
- **No** se escribe el token en ningún log, ni en `debugPrint`, ni en un
  mensaje de error.

Al cerrar la app, el token se pierde: es el comportamiento correcto de
"Remember this device" **desmarcado** (ADR-0006 §6) aplicado a todos los casos
hasta que exista el refresh.

### 6.4 Lo que se retira y lo que queda como andamiaje registrado

Se retira en M3:

- La comparación contra `mock_users.mockUsername` / `mock_users.mockPassword`
  en `SessionController.signIn`.
- `AppSpacing.loginSubmitSimulatedDelay` y su uso.
- El mensaje literal `'Incorrect username or password'` incrustado en el
  controlador, sustituido por una entrada de `AppStrings` elegida por `code`.

**Sigue vivo, y hay que decirlo:**

- `permissions` del estado se sigue rellenando con el conjunto de demostración
  de `mock_users`, porque `permissions[]` llega con `/me/bootstrap` en M5 y sin
  él las pantallas ya aprobadas que dependen del rol desaparecerían, lo que el
  owner vería como una regresión. **No autoriza nada**: en M3 no existe ninguna
  decisión de servidor que dependa de ese conjunto. Ver **P5** del §9.
- `activeSessions` sigue siendo la lista simulada: la pantalla de dispositivos
  es M4.
- `_demoServerProductVersion` sigue rellenando `ServerInfo.serverVersion`: ese
  dato solo se conoce autenticado y su endpoint es de M24b.
- El resto del panel `M0 demo states`, tal como M2 lo dejó.

---

## 7. Orden de trabajo

1. **Confirmación de alcance** (§0.3 y las preguntas del §9). Si el owner
   decide que el bootstrap del Owner no entra en M3, M3 cambia de tamaño y esta
   especificación se rehace antes de escribir una línea.
2. **Servidor — esquema**: migración `0002_identity`, índices, `GRANT`,
   registro de tablas por usuario y su prueba de build.
3. **Servidor — contraseñas**: módulo de Argon2id, configuración, mínimo duro,
   semáforo de concurrencia, ejecución en hilo, rehash en línea y lista de
   denegación. Con pruebas propias, independientes del HTTP.
4. **Servidor — bootstrap**: fase de preparación, advisory lock clave 2, los
   tres caminos (existe / se crea / falla al arrancar) y sus pruebas.
5. **Servidor — endpoint**: `POST /api/v1/auth/login`, registro en
   `public_endpoints.py`, límites, `problem+json`, emisión del token, creación
   de la sesión, **y las pruebas de no divulgación R1–R6**.
6. **Cliente**: modelos, `AuthRepository`, `SessionController.signIn` real,
   cadenas localizadas, retirada del andamiaje y pruebas de widget y de
   controlador.
7. **Integración real** cliente↔servidor: login correcto, login incorrecto y
   cliente demasiado antiguo contra un servidor de verdad con base de datos de
   verdad.
8. **Code review · revisión de seguridad · OWNER TEST PACKAGE** partido en dos:
   lo que ejecuto yo (infraestructura, tiempos, permisos de rol) y lo que juzga
   el owner (comportamiento visible).

Los pasos 2, 3 y 4 son secuenciales entre sí. El paso 6 puede empezar en cuanto
el contrato del §3 esté congelado, sin esperar al 5.

**La revisión de seguridad es obligatoria** y no opcional: M3 añade la primera
credencial persistente del producto, el primer endpoint público que acepta
secretos y el primer arranque que lee una contraseña del entorno.

---

## 8. Limitaciones conocidas que M3 va a dejar

### 8.1 De sesión

1. **No hay refresh, ni logout, ni lista de dispositivos.** La sesión muere a
   los 15 minutos y el usuario tiene que volver a entrar. En M3 **nada lo
   detecta**, porque ningún endpoint exige el token: el cliente no se enterará
   de que caducó hasta que M4 haga que sirva para algo.
2. **"Remember this device" no recuerda nada.** Se envía, se guarda en la fila
   de sesión y no tiene efecto observable hasta M4.
3. **El access token se emite y se persiste, pero ningún endpoint lo valida
   todavía.** No existe la caché de sesiones en proceso ni la invalidación por
   `LISTEN/NOTIFY` de ADR-0006 §5. Lo que M3 sí puede demostrar con una prueba
   automática es que el token es real y está ligado: la fila de `session`
   existe, su `access_token_hash` es exactamente el SHA-256 del token
   devuelto, y su caducidad es la anunciada en `expires_in`.

### 8.2 De usuarios

4. **Un solo usuario en toda la instancia**, el Owner. No hay invitaciones ni
   registro hasta M24a, así que el aislamiento multiusuario de D-03 no se puede
   probar en M3.
5. **No hay recuperación de contraseña de ninguna clase.** Sin SMTP (D-75), sin
   reseteo por administrador (necesita `users.manage`, M24a) y sin el
   *break-glass* del Owner (D-88, pendiente de diseño y bloqueante de M5b). Si
   el owner olvida la contraseña que puso en el `.env`, **la única salida es
   borrar la fila del Owner en la base de datos y reiniciar**. Debe constar en
   el Owner Test Package con esas palabras. **Nunca desactivarla** (poner
   `status = 'disabled'`) como sustituto de borrarla: el bootstrap solo crea
   un Owner nuevo cuando no existe ninguna fila con `role = 'owner'`, activa o
   no (§4.2, revisión de código y auditoría de seguridad de M3, A2), así que
   desactivar en vez de borrar deja el hueco de "Owner" ocupado por una fila
   fantasma que el operador ya no puede usar para entrar, y que además
   bloquea el bootstrap de uno nuevo con el mismo username.
6. **`role` existe como columna y no autoriza nada.** Ningún permiso se evalúa
   en M3; `permissions[]` es de M5.
7. **Una cuenta desactivada es indistinguible de una inexistente** para quien
   intenta entrar (§3.4). Es deliberado.

### 8.3 De trazabilidad

8. **No hay auditoría.** Ni de la creación del Owner, ni de los logins, ni de
   los fallos. Solo log estructurado, que no es append-only ni tiene retención
   propia. Las entradas **no se pueden rellenar hacia atrás**: una instancia
   arrancada en M3 nunca tendrá la entrada de auditoría de la creación de su
   Owner (§4.4).
9. **No hay Security Reconciliation Journal** (D-88), así que la reconciliación
   tras restaurar (M25) no verá nada de lo ocurrido antes de M5b.

### 8.4 De configuración

10. **La contraseña del Owner queda en el `.env` en disco** salvo que el
    operador la retire después del primer arranque, que es lo que el servidor
    le recomienda en el log. Y, como ya documentó M1, `/proc/<pid>/environ`
    conserva la cadena original aunque el proceso la descarte: los ficheros
    `…_FILE` son la vía recomendada y el motivo por el que se admiten.

### 8.5 Heredadas de M2

11. **Los contadores de límite viven en la memoria del proceso** —tanto el de
    IP como el de cuenta—: reiniciar `api` los reinicia, y con varias
    instancias el límite efectivo se multiplica.
12. **No se interpreta `X-Forwarded-For`**, así que tras un proxy inverso el
    límite de 5/min por IP cuenta la IP del proxy y **protege mucho menos de lo
    que parece** en ese despliegue. En un endpoint de login esto pesa más que
    en el handshake; se resuelve en M26, con configuración explícita, y hasta
    entonces se documenta en el despliegue.
13. **`server_features[]` sigue vacía.** M3 no añade ninguna función opcional
    de instancia: `invitations.preview` y `lastfm.callback` siguen sin existir.

### 8.6 De la revisión de código y la auditoría de seguridad de M3 (A8)

Dos hallazgos que se documentan aquí en vez de "arreglarse": el primero es un
límite de capacidad inherente a la arquitectura, y el segundo no tiene ningún
efecto observable hasta que exista algo que valide la sesión.

14. **Los logins concurrentes se serializan por el semáforo de Argon2id, y eso
    es un límite de capacidad, no un fallo.** Medido con
    `MELORA_PASSWORD_HASH_MAX_CONCURRENCY=2` (el valor de arranque de
    ADR-0006 §4): 5 logins concurrentes tardan 930 ms de pared en total
    —aproximadamente 3 tandas de 2, el tamaño del semáforo—, con latencias
    por petición individual entre 154 ms y 337 ms según cuánto esperen su
    turno. El semáforo es del proceso y lo comparten `hash` y `verify`
    (`identity/passwords.py`), así que un atacante distribuido que mantenga
    ocupados los `max_concurrency` permisos puede **retrasar** logins
    legítimos mientras dura el ataque. Es inherente a exigir Argon2id de
    verdad en un despliegue autohospedado (sin él, R3/R4 de §3.4 no se
    sostienen) y está acotado: no hay corrupción de datos ni caída del
    proceso, solo cola.
15. **Desactivar una cuenta después de emitir su sesión no revoca esa sesión.**
    Verificado: la fila de `session` sigue viva con `revoked_at = NULL`, y el
    access token valdría hasta su caducidad natural (15 minutos, §8.1 punto
    3). En M3 esto no tiene impacto observable porque ningún endpoint exige
    el Bearer. **M4 debe comprobar `status` de `app_user` al validar la
    sesión, no solo la caducidad del token** — de lo contrario, desactivar a
    un usuario no lo desconecta hasta que su sesión caduque sola.

---

## 9. Preguntas para el owner

### Respondidas (2026-09-25)

| Pregunta | Respuesta del owner | Consecuencia |
|---|---|---|
| ¿Entra en M3 el bootstrap del Owner desde `.env`? | **Sí** | §0.3 queda confirmado: M3 lo incluye y M5 se queda con invitaciones, registro, roles y permisos. El paso 1 del §7 está cerrado y se puede escribir código. |
| ¿Qué muestra la app tras iniciar sesión? | **Mantener los datos simulados de M0** | Entrar no vacía la app. Cada pantalla pasa a datos reales en su milestone; hasta entonces sigue el contenido de ejemplo, y eso **no** es una regresión. |
| ¿Con qué se inicia sesión? | **Solo nombre de usuario** | El email se guarda pero no autentica. Añadir login por email después es aditivo (ADR-0011 §5) y no rompe nada. |
| Si se pierde la contraseña del Owner, ¿qué hacemos? | **Aceptarlo y documentar la salida** | No se adelanta el *break-glass* de M5b. El OWNER TEST PACKAGE de M3 llevará los pasos exactos: borrar la fila del Owner y reiniciar, que lo recrea desde el `.env`. |

Decisiones tomadas por mí sobre el resto de preguntas abiertas, por no
necesitar criterio de producto:

- **P2 (cuenta desactivada):** mensaje genérico, indistinguible de credenciales
  incorrectas. Distinguirla convertiría el login en un oráculo de qué cuentas
  existen y cuáles se han desactivado.
- **P7 (`.env.example`):** **no se crea.** El owner lo tiene prohibido de forma
  explícita y `.gitignore` lo excluye; `docs/implementation-plan.md` §19 ya lo
  registra como bloqueado hasta su verificación. Si ADR-0006 §7 da por hecho
  que el repositorio lleva uno, es el ADR el que va por detrás de la decisión
  del owner. Las variables `MELORA_OWNER_*` se documentan en el OWNER TEST
  PACKAGE, no en un fichero versionado.
- **P4 y P6:** se aceptan los valores propuestos (TTL 900 s, curva del retardo
  progresivo, concurrencia de hashing 2) y quedan como limitación conocida
  hasta que haya medidas reales en el servidor del owner.

### Restantes



**P1 — ¿Qué es el "Bootstrap" de M5?** Esta especificación asume que es
`GET /api/v1/me/bootstrap` y que, por tanto, el bootstrap del Owner desde
`.env` cabe en M3 sin robarle nada a M5 (§0.2). Si querías decir el bootstrap
del Owner, hay que decidir entre: (a) adelantarlo igualmente a M3, porque sin
usuarios no hay login que probar, y dejar a M5 solo `/me/bootstrap`, permisos y
roles; o (b) mover M3 entero detrás de M5, lo que convierte "login" en el
cuarto milestone de la cadena y deja M5 sin forma de probarse tampoco. La
recomendación es (a).

**P2 — Cuenta desactivada: ¿mensaje genérico?** Propuesta: sí, mismo
`401 auth.invalid_credentials` y mismo tiempo, para no convertir el login en un
enumerador de cuentas (§3.4). El coste es que una persona desactivada no sabe
por qué no entra y tiene que preguntar al administrador.

**P3 — ¿Se podrá entrar con el email además del username?** Propuesta: no. La
pantalla aprobada rotula "Username", el email no se verifica en v1 y admitir
dos identificadores duplica la superficie de enumeración.

**P4 — La sesión de M3 se acaba en silencio a los 15 minutos** y el cliente no
lo detecta, porque todavía no hay ningún endpoint que exija el token (§8.1). La
alternativa es traer el refresh de M4 a M3, lo que casi duplica el milestone y
mete la parte más delicada de la cadena de autenticación —rotación, familias,
detección de reutilización, ventana de gracia— en el mismo lote que el primer
login. Propuesta: dejarlo en M4, como dice el plan.

**P5 — El cliente conserva el conjunto de permisos de demostración de M0**
hasta que M5 traiga `permissions[]` (§6.4). Sin él, las pantallas ya aprobadas
que dependen del rol desaparecerían tras iniciar sesión y parecería una
regresión. ¿Se acepta que ese andamiaje siga visible un milestone más, o
prefieres ver la app "pelada" después del login desde ya?

**P6 — Valores a calibrar**, todos marcados como pendientes en ADR-0006
(residuo 6): TTL del access token (propuesto **900 s**), retardo progresivo por
cuenta (propuesto `min(0,5 s × 2^(k−11), 10 s)` a partir del fallo 11) y
concurrencia máxima de verificación de Argon2id (propuesta **2**). ¿Se aprueban
como valores de arranque o prefieres otros?

**P7 — `.env.example` con `MELORA_OWNER_*`.** El plan (§10) dice que un
`.env.example` sin verificar bloquea su inclusión en Git. M3 necesita
documentar tres variables nuevas. ¿Lo verificas tú al cerrar M3 —añadiéndolo al
Owner Test Package— o se queda fuera de Git y solo vive en la documentación?

**P8 — Recuperación si olvidas la contraseña del Owner.** En M3 no existe
ninguna (§8.2, punto 5) y la única salida es tocar la base de datos. ¿Lo
aceptas hasta que M5b cierre el diseño del *break-glass*, o prefieres que M3
entregue un comando de operador `melora reset-owner-password`, que sería un
mecanismo nuevo no cubierto por ningún ADR y que habría que decidir en uno?
