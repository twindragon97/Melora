# ADR-0006: Autenticación, sesiones, permisos y custodia de secretos

- Status: Accepted
- Date: 2026-09-12
- **Enmienda de M27 (2026-10-25), al final del documento:** §9, el ticket de artwork lleva **`prf="*"`**, aceptado **sólo** cuando el recurso que espera la ruta es artwork; `mint_artwork_ticket` no recibe perfil; y la carátula exige sesión viva en cada petición pero **no** `playback.use`. Fuente: `docs/specifications/m27-artwork.md` §1.8 y §4 ([DA-1]), aprobada en **D-248**; auditoría de diseño Aud-C7 y Aud-C8.
- **Revisión 2026-09-16 (D-88 a D-94):** emisión atómica al Security Reconciliation Journal, estado **`CREDENTIAL_RESET_REQUIRED`**, tres flujos de recuperación sin email (incluido el *break-glass* del Owner), revocación total de sesiones tras restaurar, invitaciones del usuario eliminado y retención de 30 días, auditoría de la reconciliación y precisión del keyring.
- **Revisión 2026-09-12:** incorpora **D-77** en su parte de permisos. **Cierra el residuo 5** ("nombres definitivos de las capabilities"), que este ADR había dejado abierto: los nombres son ahora **estables, semánticos, con segmentos separados por puntos y deliberadamente desligados de cualquier elemento visual de la UI**, y **el servidor es la fuente de verdad**. El catálogo del §1 se **revisa y renombra** conforme a ese criterio; la tabla de cambios está en §1.1. Secciones afectadas: §1, §1.1, §2, §3, §8, "Qué queda abierto" y "Validation". Impacto fuera de este ADR: ADR-0005 §7.5/§10/§12, ADR-0009 §3 y §9, y ADR-0011 §8 citan nombres antiguos y deben leerse con §1.1.
- **Revisión 2026-09-15:** incorpora **D-85** (auditoría seudonimizada al eliminar un usuario), **D-86** (reaplicación desde tombstone tras restaurar un backup, en su parte de auditoría) y **D-87** (`permissions[]` frente a `server_features[]`). **§13 se reescribe**: la auditoría es append-only, `InstanceState`, con retención propia, y la eliminación de un usuario **seudonimiza** actor y objetivo en lugar de borrar; la operación es idempotente y reaplicable desde el tombstone (§13.3–§13.4). **§3** sustituye el tombstone con `user_id` por uno con digest con clave y seudónimo aleatorio. **§10** añade la subclave `k_tombstone`. **Nomenclatura (D-87):** el campo de `/me/bootstrap` que lista lo que puede hacer el usuario autenticado es **`permissions[]`**; en el texto vigente de este ADR "capability" pasa a "permiso" o "identificador de permiso" (mismo concepto, mismos identificadores de D-77) y `capabilities_version` pasa a `permissions_version`. Las líneas de revisión anteriores se conservan con su terminología original. Secciones afectadas: §1, §1.1, §2, §3, §5, §7, §8, §10, §11, §13, "Rationale", "Consequences", "Qué queda abierto" y "Validation". Impacto fuera de este ADR: ADR-0004 (categoría `InstanceState`, registro de tombstones, reconciliación tras restaurar) y ADR-0011 (nombre del campo en `/me/bootstrap` y lectura de auditoría).
- Cierra: formato de tokens, catálogo de permisos, **autorización de las URLs de artwork y de streaming** (tensión §0.1-4), **gestión de la clave maestra** (diferida explícitamente por D-29 y por ADR-0004 §6) y **tratamiento de la auditoría al eliminar un usuario y su retención** (D-85).
- Decisiones vinculantes que lo condicionan: **D-05** (administración en el cliente; permisos validados en cada petición; nunca confiar en un `role` del cliente), **D-06** (bootstrap del Owner desde `.env`, después manda la BD; invitaciones revocables, caducables, de un solo uso, con rol inicial), **D-23** (handshake público mínimo + rate limiting; ampliado por D-73), **D-24** (roles sobre catálogo de permisos; reglas duras de Admin/Owner; desactivar frente a eliminar), **D-25** (autenticación siempre obligatoria; lista cerrada de endpoints públicos), **D-26** (access corto, refresh rotatorio, detección de reutilización, revocación real, "Remember this device"), **D-27** (el QR solo lleva la URL), **D-28** (sesiones y dispositivos sin IP ni geolocalización; cierre individual y global), **D-29** (secretos de instancia cifrados; la clave se decide "después"), **D-41** (artwork servido por MeloraServer), **D-42** (credenciales de aplicación de Last.fm de instancia; sesión personal cifrada), **D-46** (nada social), **D-48** (TLS obligatorio fuera de red local), **D-77** (nombres de capability estables y semánticos; servidor como fuente de verdad), **D-84** (`server_features[]` en el handshake), **D-85** (auditoría seudonimizada, append-only, `InstanceState`, retención propia), **D-86** (reaplicación de eliminaciones desde tombstone tras restaurar), **D-87** (`permissions[]` es el campo de permisos del usuario; sin taxonomía `features[]` paralela).
- Depende de: ADR-0003 (módulo 1 Identity & Access, módulo 13 Platform), ADR-0004 (qué se persiste y cómo; clasificación de datos; reconciliación tras restaurar). Coordina con: ADR-0005 (permisos de cola), ADR-0007 (artwork) y ADR-0011 (el contrato congela estos nombres).
- Evidencia externa usada: `docs/specifications/integrations/lastfm.md` §2.1, §9.2 y §9.3 (protocolo verificado el 2026-09-12; **Last.fm no usa OAuth 2.0 y no ofrece parámetro `state`**).

## Context

D-25 convierte a Melora en un sistema cerrado: todo exige sesión. Eso hace que dos superficies que normalmente se dejan públicas —las imágenes y el audio— tengan que autenticarse, y que el cliente Flutter cargue bytes con componentes (widgets de imagen, reproductores nativos) que no siempre controlan las cabeceras ni sobreviven a un token de 15 minutos.

Al mismo tiempo, D-24 impone invariantes de autorización que no son un simple RBAC: un Admin no puede tocar a otro Admin, solo el Owner concede Admin, siempre hay exactamente un Owner activo y transferir Owner exige reautenticación reciente. Y D-29 deja explícitamente pendiente lo más delicado: **con qué clave se cifran los secretos persistentes y cómo se gestiona**.

D-85 añade una tensión propia: borrar a un usuario debe eliminar sus datos personales (D-24), pero **no** debe permitir que un administrador borre el rastro de sus acciones eliminando su cuenta. Y D-86 obliga a que esa decisión sobreviva a la restauración de un backup anterior al borrado.

Downtify no aporta nada aquí: es monousuario, sin autenticación, y lee las credenciales de variables de entorno en texto plano (`downtify-map.md:138`). Todo este ADR es diseño propio.

## Options considered

### A. Formato del access token
1. **JWT/PASETO firmado, sin estado.** Ventaja: validación sin tocar la base de datos. Inconvenientes: la revocación real que exigen D-24 (usuario desactivado) y D-28 (cerrar una sesión concreta) obliga igualmente a una lista de revocación consultada en cada petición, con lo que la ventaja desaparece; añade gestión de claves de firma, rotación y los errores clásicos (confusión de algoritmo, `exp` mal validado).
2. **Token opaco aleatorio validado contra la base de datos.** Revocación instantánea y autoritativa, sin criptografía propia. Coste: una lectura por petición, mitigable con caché en proceso.
3. **Elegida: token opaco** con caché de sesiones en proceso invalidada por `LISTEN/NOTIFY` (ADR-0004 §1 ya usa ese transporte). Para el tamaño objetivo —una instancia self-hosted con decenas de usuarios— la simplicidad y la revocación correcta valen más que ahorrar una lectura indexada.

### B. Autorización de bytes (artwork y streaming) — la tensión §0.1-4
1. **URLs públicas.** Rechazada: revelarían el catálogo y contradicen D-25.
2. **Solo cabecera `Authorization`.** Rechazada **como mecanismo único**: el access token dura ~15 min (D-26) y una pista larga o una pausa lo sobreviven, forzando reautenticación a mitad de reproducción y en cada reintento de `Range`; además obliga a que todos los componentes de carga de imagen y audio del cliente propaguen cabeceras de forma fiable en Android y Windows, incluido el paso por capas de caché.
3. **Token de acceso en la query string.** Rechazada: acaba en logs, en cachés y en cualquier cosa que se comparta; expone la credencial principal.
4. **Elegida: ticket firmado de corta duración en la URL, con alcance por recurso y ligado a la sesión**, aceptando además la cabecera `Authorization` como alternativa para clientes que puedan usarla.

### C. Hash de contraseñas
1. bcrypt (coste 12). Correcto, muy probado, pero no es memory-hard y su límite de 72 bytes obliga a un pre-hash cuidadoso.
2. scrypt. Memory-hard, pero con peor ergonomía de parámetros.
3. PBKDF2. Solo aceptable por requisitos de certificación; el más débil frente a GPU.
4. **Elegida: Argon2id**, ganador del Password Hashing Competition y recomendación actual de OWASP y de RFC 9106 para casos nuevos.

### D. Seudónimo del usuario eliminado en la auditoría (D-85, D-86)
1. **Borrar las entradas del usuario.** Rechazada por D-85: un administrador borraría su rastro eliminando su cuenta.
2. **Conservar `user_id` y borrar solo el perfil.** Rechazada: el `user_id` sigue enlazando con cualquier backup anterior y no cumple "no conservar identidad" en la fila de auditoría.
3. **Seudónimo derivado del `user_id`** (hash, con o sin sal global). Rechazada por D-85: es forzable o recalculable por quien tenga el `user_id` de un backup antiguo, y convierte el seudónimo en un identificador del usuario.
4. **Seudónimo aleatorio regenerado en cada aplicación.** Rechazada: tras restaurar un backup y reaplicar, el mismo usuario recibiría otro seudónimo y dejaría de poder seguirse su secuencia de acciones; la operación no sería idempotente.
5. **Elegida: seudónimo aleatorio generado una sola vez y guardado en el tombstone, localizado por un digest con clave del `user_id`** (§13.3). Estable, no derivable, reaplicable.

## Decision

### 1. Autorización por permisos, no por nombres de rol (D-05, D-24, D-77, D-87)

La unidad de autorización es el **permiso**, identificado por un **identificador de permiso** estable. Los roles son paquetes con nombre; la comprobación en el servidor **nunca** compara cadenas de rol.

**Nomenclatura (D-87), vinculante:**

- El campo de la API que describe **qué puede hacer el usuario autenticado** se llama **`permissions[]`** y viaja en `/me/bootstrap` (ADR-0011 §5). Sus entradas son exactamente los identificadores de este catálogo.
- **`server_features[]`** (handshake público, §11, D-84) describe **qué soporta la instancia**. No es un permiso, no se deriva del usuario y no se usa para autorizar.
- **No existe** ningún campo `capabilities[]` ni una taxonomía `features[]` paralela. "Capability" en D-77 y en revisiones anteriores de este ADR designa el mismo concepto que aquí se llama "permiso".

**Criterio de nomenclatura de identificadores (D-77), vinculante:**

1. **Estables**: un nombre publicado no se renombra dentro de una mayor de API; renombrarlo es un cambio incompatible (ADR-0011 §5).
2. **Semánticos y sobre el dominio**: `<dominio>[.<subdominio>].<acción>[.<ámbito>]`, en minúsculas y con **puntos** como único separador. Se eliminan los sufijos con guion (`-own`, `-global`), que mezclaban dos separadores en el mismo identificador.
3. **Nunca ligados a la UI**: prohibido `settings_screen.view`, `admin_tab.show`, `button.download` o cualquier nombre que describa una pantalla, una pestaña, un botón o un elemento visual. Un permiso describe **qué se puede hacer con los datos**, no dónde se dibuja. Si la UI cambia, el catálogo no se toca.
4. **El servidor es la fuente de verdad**: el cliente recibe sus permisos efectivos en el campo **`permissions[]`** de `/me/bootstrap` (ADR-0011 §5) **solo para decidir qué mostrar**; toda acción se vuelve a autorizar en el servidor (D-05). Ocultar en la UI no es seguridad.
5. **Granularidad mínima útil**: se prefiere el permiso más grueso que siga permitiendo mínimo privilegio. Las acciones destructivas o exclusivas del Owner se mantienen separadas.

Catálogo (nombres **congelados** por el contrato de API, ADR-0011 §5):

| Dominio | Identificadores de permiso |
|---|---|
| Biblioteca y reproducción | `library.read`, `library.manage.own`, `playlists.manage.own`, `playback.use`, `profile.manage.own` |
| Descargas (ADR-0005 §12) | `downloads.request`, `downloads.manage.own`, `downloads.queue.read`, `downloads.queue.manage`, `downloads.settings.manage` |
| Catálogo y medios | `catalog.correct` (rebind/merge/split de ADR-0001 §9), `media.delete` |
| Usuarios | `users.read`, `users.manage`, `users.delete`, `users.roles.assign`, `users.roles.assign.admin` (**solo Owner**) |
| Invitaciones | `invitations.manage` |
| Servidor | `server.settings.read`, `server.settings.manage`, `server.status.read`, `providers.credentials.manage`, `server.maintenance.run`, `audit.read` |
| Propietario | `owner.transfer` (**solo Owner**, con reautenticación reciente) |

Significado de los que no son obvios:

- `downloads.manage.own`: cancelar, reintentar y repriorizar **las solicitudes propias**. No otorga visibilidad de la cola global ni de otros solicitantes (D-34).
- `downloads.queue.read`: leer la **cola global con atribución** (D-45). La cola propia no requiere ningún permiso.
- `downloads.queue.manage`: reordenar, pausar/reanudar y cancelar administrativamente la cola global (D-35). **Absorbe** la antigua `downloads.queue.pause`, porque pausar sin poder gestionar no es un privilegio separable en la práctica.
- `users.manage`: desactivar y reactivar usuarios y restablecer su contraseña. **No** incluye eliminar ni cambiar roles.
- `users.roles.assign`: asignar el rol Listener. `users.roles.assign.admin` es exclusivo del Owner (D-24).
- `invitations.manage`: crear, listar y revocar invitaciones. El rol ofrecible sigue acotado por §2 y §7.
- `server.status.read`: leer estado operativo y salud de proveedores (D-40). Se separa de `server.settings.read` porque mirar si el proveedor está degradado no debería exigir ver la configuración.
- `server.maintenance.run`: ejecutar tareas de mantenimiento (limpiezas, reconciliaciones, regeneraciones).
- `audit.read`: leer la auditoría de instancia (§13.6). No existe ningún permiso para editarla ni borrarla.

Paquetes de rol (D-05 amplía a la matriz exacta):

- **Listener**: `library.read`, `library.manage.own`, `playlists.manage.own`, `playback.use`, `profile.manage.own`, `downloads.request`, `downloads.manage.own`. `downloads.request` es concedible y **retirable** individualmente (D-35).
- **Admin**: lo del Listener + `users.read`, `users.manage`, `users.delete`, `users.roles.assign`, `invitations.manage`, `downloads.queue.read`, `downloads.queue.manage`, `downloads.settings.manage`, `server.settings.read`, `server.settings.manage`, `server.status.read`, `providers.credentials.manage`, `server.maintenance.run`, `audit.read`, `catalog.correct`, `media.delete`.
- **Owner**: todos, incluidos `users.roles.assign.admin` y `owner.transfer`.

Reglas de evaluación:
1. Validar el access token → 2. identificar al usuario y su sesión → 3. cargar sus permisos efectivos **persistidos en el servidor** → 4. comprobar el permiso requerido **y las reglas de objetivo del §2** → 5. permitir o `403`. Literalmente D-05.
2. Las excepciones individuales se modelan como concesiones/revocaciones por usuario sobre el paquete del rol, con `permissions_version` por usuario para invalidar cachés.
3. Ocultar en la UI no es seguridad (D-05). Toda pantalla administrativa tiene su comprobación de servidor.

### 1.1 Qué nombres cambian respecto al catálogo propuesto antes de D-77

La revisión no añade privilegios: **renombra y consolida**. Ningún actor gana acceso a algo que antes no podía hacer.

| Nombre anterior | Nombre vigente | Motivo |
|---|---|---|
| `library.manage-own` | `library.manage.own` | Separador único: puntos, sin guiones |
| `playlist.manage-own` | `playlists.manage.own` | Dominio en plural, como el resto; separador único |
| `profile.manage-own` | `profile.manage.own` | Separador único |
| `downloads.cancel-own`, `downloads.prioritize-own`, `downloads.retry-own` | `downloads.manage.own` | **Consolidación**: siempre se concedían juntas y siempre operan sobre la solicitud propia |
| `downloads.queue.read-global` | `downloads.queue.read` | El ámbito global ya está implícito: leer la cola propia no requiere permiso |
| `downloads.queue.pause` | `downloads.queue.manage` | **Consolidación**: pausar es una operación de gestión de la cola global |
| `downloads.settings.write` | `downloads.settings.manage` | Verbo uniforme `manage` para escritura de configuración |
| `users.invite` | `invitations.manage` | La invitación es un recurso propio, con creación **y revocación**; el nombre anterior solo describía la creación |
| `users.disable`, `users.password.reset` | `users.manage` | **Consolidación**: administración no destructiva del usuario |
| `users.role.assign-listener` | `users.roles.assign` | Separador único; el rol concreto lo acota §2, no el nombre |
| `users.role.assign-admin` | `users.roles.assign.admin` | Separador único; sigue siendo exclusivo del Owner |
| `server.settings.write` | `server.settings.manage` | Verbo uniforme |
| `providers.credentials.write` | `providers.credentials.manage` | Verbo uniforme |
| `server.maintenance` | `server.maintenance.run` | Un identificador de permiso debe nombrar una acción, no un área |
| — | `server.status.read` | **Nuevo** (ejemplo explícito de D-77): leer salud y estado operativo sin ver la configuración |
| `library.read`, `playback.use`, `downloads.request`, `downloads.queue.manage`, `catalog.correct`, `media.delete`, `users.read`, `users.delete`, `server.settings.read`, `audit.read`, `owner.transfer` | **sin cambios** | Ya cumplían el criterio de D-77 |

**Nombres de campo (D-87)**, además de los identificadores:

| Nombre anterior | Nombre vigente | Motivo |
|---|---|---|
| campo `capabilities[]` de `/me/bootstrap` | **`permissions[]`** | D-87: describe lo que puede hacer el usuario autenticado; no debe confundirse con `server_features[]` |
| `capabilities_version` (por usuario) | `permissions_version` | Coherencia con el nombre del campo |
| campo `capabilities[]` del handshake (D-73) | `server_features[]` | D-84, ya aplicado en §11 |

**Propagación de nombres completada el 2026-09-15:** ADR-0005, ADR-0009, ADR-0010 y ADR-0011 ya usan los nombres de estas tablas (`permissions[]`, `permissions_version`, `account.permissions_changed` y los identificadores de permiso de D-77). Las menciones a nombres antiguos que quedan en otros documentos son historial de revisiones, no nomenclatura vigente.

### 2. Reglas duras de D-24 como invariantes de autorización

No son comprobaciones sueltas: son una función `canActOn(actor, target, action)` aplicada **antes** del permiso, porque el permiso solo no las expresa.

| Regla (D-24) | Implementación |
|---|---|
| Un Admin no modifica, degrada, desactiva ni elimina a otro Admin | `target.role = admin ∧ actor.role ≠ owner ⇒ deny` |
| Un Admin no modifica al Owner | `target.role = owner ∧ actor.role ≠ owner ⇒ deny` (y el Owner tampoco puede eliminarse a sí mismo) |
| Un Admin no se concede permisos superiores | Los permisos concedibles son un subconjunto cerrado; `users.roles.assign.admin` solo lo tiene el Owner; ningún permiso permite editar el propio paquete |
| Solo el Owner concede o retira Admin | permiso exclusivo + regla de objetivo |
| Exactamente un Owner activo | **Índice único parcial** `WHERE role = 'owner' AND status = 'active'` (ADR-0004 §1). Invariante de base de datos, no de código |
| Transferencia de Owner | Exclusiva del Owner, exige reautenticación reciente (§8), es **una sola transacción** que degrada al actual a Admin y promueve al destino a Owner; auditada; revoca las sesiones del nuevo Owner para forzar credenciales frescas |

Todas las denegaciones producen `403` con un motivo estable y **sin filtrar** si el objetivo existe cuando el actor no puede verlo.

### 3. Desactivar frente a eliminar (D-24)

**Desactivar** (reversible, `users.manage`): `status = 'disabled'`. Efectos inmediatos: se revocan todas sus sesiones y refresh tokens, el refresh deja de emitir, y la caché de sesiones (§5) recibe la invalidación por `NOTIFY`, de modo que sus access tokens vivos dejan de valer en menos de un segundo. Sus datos se conservan íntegros. Reactivar no resucita sesiones.

**Eliminar** (destructivo, `users.delete`, con confirmación y reautenticación reciente): se borran en una transacción sus datos privados —playlists e ítems, likes, historial, álbumes guardados, follows, preferencias, mixes, estado de sincronización de loved, outbox de scrobbles, vinculación y `session_key` de Last.fm (ToS 9.3), sesiones, refresh tokens, invitaciones que creó y que sigan pendientes, y sus filas `job_requester` (ADR-0005 §14)—.

Lo que **no** se borra:
- **El audio y el artwork de la pool** (D-24 explícito, ADR-0004 §3).
- El catálogo, las correcciones de matching y los `AudioAsset` (no son datos privados).
- La **auditoría** (D-85): **se seudonimiza, no se borra** (§13.3). En la misma transacción se obtiene o crea el tombstone del usuario, `user_tombstone(id, subject_digest, digest_key_version, pseudonym, deleted_at)`, **sin PII y sin el `user_id` en claro** (§13.3), y se aplica la seudonimización **antes** de borrar la fila del usuario.

El Owner no puede eliminarse sin transferir antes la propiedad (D-24, §2); tras la transferencia, sus entradas de auditoría conservan `actor_role_at_time = owner` para las acciones que hizo como Owner.

Si borrar al último solicitante deja un job sin solicitantes activos, se aplica ADR-0005 §7.3.

### 4. Contraseñas: Argon2id

**Algoritmo: Argon2id.** Parámetros de arranque, almacenados en la propia cadena PHC (`$argon2id$v=19$m=65536,t=3,p=1$…`):

| Parámetro | Valor | Motivo |
|---|---|---|
| `m` (memoria) | 65536 KiB (64 MiB) | Segunda configuración recomendada por RFC 9106; encarece de verdad el ataque con GPU/ASIC |
| `t` (iteraciones) | 3 | Con 64 MiB da un objetivo de ~200–500 ms en hardware modesto |
| `p` (paralelismo) | 1 | Melora se autohospeda en máquinas pequeñas (mini-PC, NAS, SBC); `p>1` no aporta si no hay núcleos libres |
| Salt | 16 bytes aleatorios por usuario | Generado por la librería |
| Salida | 32 bytes | — |

Reglas:
- **Rehash en línea:** si al validar un login la cadena PHC no coincide con los parámetros vigentes, se recalcula con los nuevos y se guarda. Permite subir el coste con el tiempo sin migración ni reseteos.
- **Parámetros configurables** por instancia, con un mínimo duro por debajo del cual el servidor se niega a arrancar.
- **Sin pepper en v1**: obligaría a atar los hashes a la clave maestra y convertiría su pérdida o rotación en un evento de reseteo masivo de contraseñas. El beneficio marginal frente a Argon2id con 64 MiB no lo justifica en este perfil de despliegue. Queda documentado como revisitable.
- Enlace obligatorio contra una implementación nativa (libargon2); una implementación pura en Python sería tan lenta que empujaría a bajar los parámetros, que es exactamente el fallo que se quiere evitar.
- Política de contraseña: longitud mínima 10, máxima 256, **sin reglas de composición**, con lista de denegación de contraseñas triviales. Comparación en tiempo constante y coste de verificación equivalente para usuario inexistente y contraseña incorrecta, para no permitir enumeración por tiempo.
- Cambiar la contraseña **revoca todas las demás sesiones** (D-28) y exige la contraseña actual.

### 5. Access tokens, sesiones y revocación (D-25, D-26, D-28)

**Access token**: cadena opaca de 256 bits de entropía, transportada en `Authorization: Bearer`. TTL por defecto **15 minutos**, configurable en el servidor (D-26). Se persiste solo su hash SHA-256.

**Validación**: búsqueda por hash contra una **caché de sesiones en proceso** (estado de la sesión, del usuario y `permissions_version`), refrescada por `LISTEN/NOTIFY` y con recarga periódica de seguridad. Consecuencia: revocar una sesión, desactivar un usuario o cambiar sus permisos surte efecto en **menos de un segundo** en todos los procesos `melora-api`, sin esperar a que expire nada.

**No se usan cookies.** Al no haber autenticación ambiental, no hay CSRF que mitigar y no se emiten tokens CSRF. Si algún día existiera un cliente web con cookies, esta decisión debe revisarse (es la única razón por la que `server.md` menciona CSRF).

**Sesión** (tabla `session`, D-28): `id`, `user_id`, `device_name`, `platform`, `created_at`, `last_seen_at`, `remember_device`, `reauth_at`, `revoked_at`, `revoke_reason`. **No se persisten IP ni geolocalización**, ni siquiera derivadas. El modelo es genérico para admitir un futuro cliente de TV (D-07).

Operaciones: cerrar **esta** sesión, cerrar **las demás**, cerrar **todas** (D-28). Revocación en cascada obligatoria ante: cambio de contraseña, cambio de rol, desactivación, eliminación, transferencia de Owner y detección de reutilización de refresh.

### 6. Refresh rotatorio y detección de reutilización (D-26)

`refresh_token` = `(session_id, secreto de 256 bits)`; se guarda **solo el hash** (ADR-0004 §6). Cada token pertenece a una **familia** (la sesión) y tiene estado `active` | `rotated` | `revoked`, con `replaced_by`.

Uso correcto: se valida, se emite un par nuevo y el anterior pasa a `rotated`. Uso de un token `rotated` o `revoked` ⇒ **reutilización**: se revoca la familia entera (la sesión), se registra un evento de seguridad auditado y se informa al usuario en su lista de sesiones y en el siguiente inicio de sesión.

**Ventana de gracia de reintento**: reutilizar el token inmediatamente anterior **dentro de 10 segundos y desde la misma sesión** devuelve de forma idempotente el mismo par ya emitido, en lugar de disparar la revocación. Sin esto, una red móvil que corta la respuesta del refresh deja al usuario fuera de su cuenta con regularidad. Es un intercambio consciente: un atacante que use el token robado dentro de esa ventana pasa desapercibido. Valor configurable; poner `0` desactiva la gracia.

> **Nota de implementación (M4, 2026-09-26).** Lo implementado se desvía de este
> párrafo en dos puntos, los dos documentados y razonados en
> `docs/specifications/m4-sessions.md` §4.3, y el requisito de seguridad queda
> intacto en ambos:
>
> 1. **Devuelve un par nuevo, no el mismo par.** Devolver el par anterior
>    exigiría conservar los tokens en claro durante la ventana, que es el único
>    sitio del sistema donde viviría una credencial descifrable, y además no
>    funcionaría con más de un proceso `melora-api`.
> 2. **La ventana por defecto es de 60 s, no de 10.** Se mide contra el
>    `used_at` que escribe el servidor, así que un cliente que no consiga
>    reintentar dentro de ella no tiene gracia ninguna, y diez segundos es
>    rutinario para un móvil que pierde cobertura. Lo señaló la auditoría de
>    seguridad de M4. El punto 6 de las preguntas abiertas de este ADR ya
>    preveía calibrar este valor con uso real: esto es la primera calibración,
>    y sigue pendiente de la segunda.

**"Remember this device"** (D-26):

| Modo | Refresh TTL | Persistencia en el cliente | Marca en el servidor |
|---|---|---|---|
| Marcado | 90 días deslizantes, con tope absoluto configurable (propuesto 180 días) | Almacenamiento seguro del sistema | `remember_device = true` |
| Desmarcado | 24 horas | **Solo memoria**; se pierde al cerrar la app | `remember_device = false` |

El servidor no puede obligar al cliente a olvidar, así que aplica además el TTL corto: aunque un cliente guardara el token indebidamente, la sesión muere igual.

### 7. Invitaciones y bootstrap (D-06)

**Invitaciones** (`invitations.manage`): secreto de 128 bits, guardado **solo como hash** (ADR-0004 §2). Campos: creador, rol inicial, `expires_at` (por defecto 7 días, configurable), `max_uses` (por defecto **1**), `uses`, `revoked_at`. El rol inicial está acotado por los permisos del creador: **un Admin no puede emitir una invitación de Admin**; solo el Owner (§2). Revocables en cualquier momento y consumidas de forma atómica (`UPDATE … WHERE uses < max_uses AND revoked_at IS NULL AND expires_at > now()`), de modo que dos registros simultáneos no comparten un solo uso.

Entrega del token: **enlace o código** que el creador comparte por el medio que quiera. **Sin SMTP en v1**; el correo sigue siendo residuo abierto de D-06, y D-75 confirma que en v1 **no hay email ni ningún sistema externo de notificación**.

**Bootstrap del Owner**: al arrancar, dentro de un *advisory lock* para que N procesos `api` no compitan (clave 2 del registro canónico `docs/specifications/advisory-lock-keys.md`):
1. ¿Existe un Owner activo? Entonces **se ignoran por completo** las variables del `.env`. Cambiar el `.env` y reiniciar no altera al Owner ni restablece su contraseña (D-06 literal). Se registra en el log que las variables se han ignorado.
2. ¿No existe? Se leen y validan `MELORA_OWNER_USERNAME`, `MELORA_OWNER_EMAIL`, `MELORA_OWNER_PASSWORD` (aceptando la variante `…_FILE` para secretos de fichero), se crea el Owner con Argon2id y se audita.
3. ¿No existe Owner y faltan o no son válidas las variables? El servidor **falla al arrancar con un mensaje claro**. Deliberadamente **no** se expone un endpoint público de "configuración inicial": sería una toma de control trivial para quien llegue primero a una instancia recién publicada.
4. Tras el primer arranque correcto, el servidor avisa de que conviene retirar la contraseña del `.env`.

`.env` nunca se versiona; el repositorio solo lleva `.env.example` (D-06).

### 8. Reautenticación para operaciones críticas

`POST /auth/reauth` (contraseña de la sesión actual) actualiza `session.reauth_at`. Una operación crítica exige `now() - reauth_at <= 5 min`, comprobado **en el servidor y por petición**.

Operaciones críticas: `owner.transfer` (exigido por D-24), eliminar un usuario (`users.delete`), conceder o retirar Admin (`users.roles.assign.admin`), cambiar la propia contraseña o el propio email, escribir credenciales de proveedor (`providers.credentials.manage`, D-29, D-42), borrar medios de la pool (`media.delete`), rotar la clave maestra, **cambiar la retención de la auditoría** (§13.5) y abrir el registro público si llegara a existir.

Este mismo punto es el enganche natural para un segundo factor (UI-Q36), que queda fuera de v1.

### 9. Cierre de la tensión D-41/D-25: cómo se autorizan artwork y streaming

**Decisión: tickets firmados de corta duración en la URL, con la cabecera `Authorization` aceptada como alternativa equivalente.**

Un **MediaTicket** es una cadena opaca `base64url(payload) + "." + base64url(HMAC-SHA256(k_media, payload))` donde `payload` contiene:

`v` (versión) · `sub` (user_id) · `sid` (session_id) · `res` (`audio` | `artwork` | `mosaic`) · `rid` (identificador del recurso concreto: asset, artwork o `mosaic_key`) · `prf` (perfil o tamaño permitido) · `exp` · `nonce`.

Reglas:

1. **Alcance mínimo**: un ticket vale para **un recurso y un usuario**. No existe un ticket "para todo el artwork".
2. **Ligado a la sesión**: el servidor comprueba `sid` contra la caché de sesiones del §5. Cerrar sesión, desactivar o eliminar al usuario **invalida los tickets ya emitidos en menos de un segundo**. Esto es lo que hace aceptable ponerlos en la URL: no son credenciales autónomas.
3. **TTL por tipo**: `artwork` 24 h (permite cachear en el cliente y evita firmar en cada scroll), `mosaic` 24 h, `audio` 6 h (una pista larga, con pausas y reintentos de `Range`, no puede quedarse sin autorización a mitad).
4. **Nunca se pone el access token en la URL.** El ticket es un derivado de alcance estrecho, no la credencial principal.
5. La firma cubre `res`, `rid` y `prf`, así que un ticket de una imagen no sirve para otra ni para bajar audio.
6. **`Range` funciona**: la firma no incluye cabeceras de rango, de modo que el seek y los reintentos parciales no rompen la autorización.
7. **Alternativa por cabecera**: los mismos endpoints aceptan `Authorization: Bearer`. Un cliente que pueda propagar cabeceras de forma fiable no necesita tickets, y sus URLs no caducan.
8. Las respuestas JSON entregan **URL o referencia, nunca bytes** (D-41), con el ticket ya incrustado.
9. `Cache-Control: private` siempre. Las imágenes y el audio no pasan por cachés compartidas.
10. La generación del ticket usa `k_media`, una subclave derivada (§10), no la clave maestra.

11. **Se verifica sólo con la versión activa de `k_media`, así que rotar la
    clave maestra invalida todos los tickets vivos** (añadido el 2026-10-12 al
    implementar M17 P1). Conviene decirlo porque el §10 induce a pensar lo
    contrario: allí las versiones antiguas se conservan «hasta que no queden
    filas que las usen», y **un ticket no es una fila** — nadie puede
    enumerarlos ni saber cuándo dejan de existir, sólo esperar su TTL.

    El efecto en la práctica es pequeño y el camino de recuperación ya está
    escrito: el cliente recibe un `401`, refresca la referencia por la API
    autenticada y reintenta el mismo `Range` sin reiniciar la pista
    (ADR-0008 §5.2). Es el mismo camino que para un ticket caducado, sólo que
    el motivo es firma inválida.

    Lo que **no** se hace, y es la decisión: no se acepta una versión retirada
    de la clave para que los tickets emitidos antes sigan valiendo. Aceptar
    firmas de una clave que se está retirando precisamente por sospecha de
    fuga vaciaría el motivo de rotarla. Quien rote una clave debe saber que
    corta las reproducciones en curso; con TTL de 6 h, el coste máximo es que
    cada cliente activo pida una referencia nueva.

12. **El ticket no puede aparecer en el log de acceso, y por defecto aparecía**
    (encontrado e instrumentado el 2026-10-12, M17 P3). El log de acceso de
    Uvicorn registra la URL **con su query**, así que cada petición de rango
    escribía un ticket en claro —válido 6 h— en el log. Es el riesgo propio de
    la decisión de este apartado: poner la credencial en la URL la expone a
    todo lo que registre URLs.

    Lo cierra `MediaTicketRedactionFilter` (`platform/logging.py`), enganchado
    al manejador `access` por el `log_config` que construye
    `entrypoints/api_entrypoint.py`. Conserva el resto de la línea.

    **Medido con un Uvicorn real, con control, el 2026-10-12** —y no sólo con
    una prueba que sustituye `uvicorn.run`, que es lo único que las unitarias
    pueden comprobar—:

    ```
    log_config por defecto:  GET …&ticket=TICKETSECRETO123.FIRMAFALSA456
    log_config de Melora:    GET …&ticket=<redactado>
    ```

    El control importa: sin demostrar que el ticket **sí** se filtraría por
    defecto, el filtro no se sabe si hace algo. Quien añada otro manejador de
    logs que vea URLs tiene que colgarle este filtro también.

13. **Se comprueba el permiso en cada petición, no sólo al emitir** (D-121,
    2026-10-12). La regla 2 ya daba revocación de menos de un segundo al cerrar
    sesión o desactivar la cuenta, porque el `sid` se comprueba por petición;
    el permiso, en cambio, sólo se miraba al emitir, así que retirar
    `playback.use` no cortaba una reproducción en curso durante seis horas.
    Esa asimetría no se decidió: salió de que una cosa se comprobaba por
    petición y la otra no. Cuesta un `JOIN` en la consulta de sesión viva, que
    ya se ejecuta en cada petición y ya lee `app_user`.

Motivo de fondo: D-25 obliga a autenticar los bytes, pero un access token de 15 minutos y una cadena de widgets de imagen y reproductores nativos en Android y Windows son una combinación frágil. El ticket resuelve el desajuste de duración y de transporte **sin** dejar nada público y **sin** renunciar a la revocación real.

### 10. Gestión de la clave maestra (cierra D-29 y ADR-0004 §6)

> **Corrección de ruta (2026-09-30, M5b).** Este apartado decía
> `/data/secret.key`, y **contradecía a ADR-0004**: su §196 dice que
> `/data/instance` *no* aloja el llavero, y su §6.1 eligió la opción A --
> llavero fuera de cualquier volumen que una restauración sobrescriba. `/data`
> es precisamente lo que recoge un backup ingenuo de volúmenes. La ruta real,
> implementada en `platform/keyring.py`, es **`/keyring/secret.key`**, en su
> propio volumen, y el operador puede cambiarla con `MELORA_SECRET_KEY_FILE`.
> Se corrige aquí porque un ADR que contradice al código es peor que un ADR
> incompleto (`.claude/rules/architecture.md`: la documentación describe la
> realidad actual).

- **Origen**: `MELORA_SECRET_KEY` (32 bytes en base64) o `MELORA_SECRET_KEY_FILE`, preferida esta última por compatibilidad con secretos de fichero. Si no existe ninguna en el primer arranque, el servidor **genera una** y la escribe en `/keyring/secret.key` con permisos `0600`, avisando en el log de que debe respaldarse.
- **Comprobación de permisos**: si el fichero es legible por grupo u otros en un sistema POSIX, el servidor **se niega a arrancar**.
- **Derivación por propósito (HKDF-SHA256)**, nunca uso directo de la clave maestra:
  `k_instance_secrets` (credenciales de YouTube, D-29; API key y shared secret de Last.fm, D-42) · `k_user_secrets` (session key de Last.fm por usuario) · `k_media` (tickets del §9) · `k_tombstone` (digest del tombstone de usuario eliminado, §13.3) · `k_misc`.
  Separar `k_instance_secrets` de `k_user_secrets` cumple la exigencia de D-29 de mantener los secretos de instancia **separados** de los personales.
- **Cifrado de campo**: AEAD (XChaCha20-Poly1305, o AES-256-GCM si el entorno lo impone) con **AAD = (tabla, columna, id de fila, key_version)**. Así un ciphertext no se puede trasplantar de una fila a otra ni de un usuario a otro.
- **Versionado y rotación**: cada valor cifrado guarda `key_version`. El fichero de claves es un llavero (`{version: clave}`) con la versión activa marcada. Rotar = añadir versión, marcarla activa y recifrar en un trabajo de mantenimiento; las versiones antiguas se conservan hasta que no queden filas que las usen. **Excepción**: un digest de tombstone no puede recalcularse (el `user_id` ya no existe), así que una versión de clave referenciada por algún `user_tombstone.digest_key_version` **no se retira** mientras ese tombstone exista. El procedimiento operativo se documenta; no se implementa en esta fase.
- **Pérdida de la clave**: se pierden las credenciales de proveedor y las sesiones de Last.fm —recuperables reconfigurando y revinculando— pero **no** el catálogo, ni las cuentas, ni el audio. Las contraseñas no dependen de ella (§4, sin pepper). **También se pierde la capacidad de reaplicar automáticamente la seudonimización tras restaurar un backup anterior a una eliminación** (§13.4): en ese caso la reconciliación falla cerrada. Debe constar en la documentación de backup junto a ADR-0004 §8.
- **Nada de secretos en logs ni en respuestas**: el filtro de redacción vive en el módulo Platform; la API expone estados (`configured`, `not_configured`, `needs_update`, `auth_error`), nunca valores (D-29, D-42).

### 11. Endpoints públicos permitidos y rate limiting (D-23, D-25, D-73)

Lista **cerrada**. Todo lo demás exige sesión. D-73 amplía **el contenido** del handshake, no esta lista.

| Endpoint | Contenido | Límite de arranque |
|---|---|---|
| Handshake del servidor | `product_id`, `api_version`, `minimum_client_version`, `server_name` opcional, `authentication_required = true`, `server_features[]` de instancia (D-84; D-87: lo que puede hacer el usuario autenticado viaja en `permissions[]` de `/me/bootstrap`, nunca aquí) y, si existiera una segunda mayor, `supported_api_versions[]` (D-73, ADR-0011 §5). **Nada de estadísticas** (D-23). Estas `server_features[]` son **de servidor y públicas**; no tienen nada que ver con los `permissions[]` de usuario del §1 | 60/min por IP |
| Login | — | 5/min por IP **y** 10/hora por cuenta, con retardo progresivo en vez de bloqueo permanente (un bloqueo duro sería una denegación de servicio contra el usuario) |
| Refresh | — | 60/min por sesión |
| Registro por invitación | Requiere token válido | 5/hora por IP |
| Previsualización de invitación | Solo `valid: bool`, nombre de la instancia y rol ofrecido; respuesta en tiempo constante | 10/min por IP |
| Callback de Last.fm | §12 | 20/min por IP |
| Liveness | `200` sin cuerpo | 60/min por IP |

Implementación en el módulo Platform. Con varios procesos `melora-api`, los contadores en memoria multiplican el límite efectivo: en v1 se acepta y se documenta; si hiciera falta exactitud, los contadores pasan a PostgreSQL. Las cabeceras `X-Forwarded-For` solo se creen si provienen de un proxy declarado en la configuración; en caso contrario se usa la IP de la conexión.

D-48 se aplica en el transporte: HTTPS obligatorio fuera de direcciones privadas, HTTP tolerado solo en red local con aviso en el cliente, y **ninguna opción, en ningún punto del sistema, para desactivar la validación TLS** —tampoco en las llamadas salientes a proveedores—.

### 12. Callback de Last.fm: estado firmado de un solo uso

El protocolo verificado (`integrations/lastfm.md` §1.3 y §2.1) confirma que **Last.fm no usa OAuth 2.0 y no ofrece parámetro `state`**: el callback solo trae `token`. La seguridad la aporta Melora, tal como pide §0.1:

1. El servidor genera el token con `auth.getToken` y persiste `(token_hash, user_id, created_at, state = pending)`. **El vínculo con el usuario vive en nuestra base de datos**, no en la URL.
2. El callback público acepta únicamente un token **existente, no consumido y con menos de 60 minutos**; lo marca consumido de forma atómica.
3. Token desconocido, caducado o repetido ⇒ respuesta genérica de error. **Nunca** se crea una vinculación arbitraria.
4. El resultado no devuelve datos de usuario al navegador; el cliente consulta el estado por la API autenticada (D-15).
5. Rate limiting como el resto de endpoints públicos.

Cuando el ADR de integración cierre el flujo definitivo (incluido el fallback sin callback de `lastfm.md` §2.2.2), estas reglas se mantienen: son independientes del detalle del protocolo.

### 13. Auditoría (D-85, D-86)

#### 13.1 Qué es y qué registra

La auditoría es un registro **append-only** de acciones sensibles. Pertenece a la categoría **`InstanceState`** (D-85, ADR-0004): **no** es `UserPrivateState`, no se borra con el usuario (D-24) ni al desvincular una cuenta (D-66), y tiene **retención propia** (§13.5).

Se audita, como mínimo: creación de usuarios (bootstrap del Owner, registro por invitación), desactivación, reactivación, restablecimiento de contraseña y eliminación de usuarios; cambios de rol, concesiones y revocaciones individuales de permisos; transferencia de Owner; invitaciones creadas y revocadas; escritura de credenciales de proveedor y cambios de configuración de instancia (incluida la retención de auditoría); administración de descargas (cancelaciones administrativas, pausa/reanudación y reordenación de cola, pesos y cuotas por usuario, ADR-0005 §5.7 y §7.5); correcciones de catálogo (ADR-0001 §9) y borrado de medios; ejecuciones de mantenimiento; y eventos de seguridad (detección de reutilización de refresh). Toda acción ejecutada por un Owner o un Admin en ejercicio de un permiso administrativo del §1 queda auditada.

Estructura de una entrada (`audit_event`):

| Grupo | Campos | Tras seudonimizar |
|---|---|---|
| Hecho | `id`, `occurred_at`, `action` (identificador estable, p. ej. `users.delete`), `outcome` (`succeeded` \| `denied` \| `failed`), `resource_type`, `resource_id` | **se conservan** |
| Actor | `actor_kind` (`user` \| `system`), `actor_user_id`, `actor_display_name` (instantánea), `actor_session_id`, `actor_role_at_time`, `actor_pseudonym` | `actor_user_id`, `actor_display_name`, `actor_session_id` → `null`; `actor_pseudonym` → seudónimo; **`actor_role_at_time` se conserva** |
| Objetivo usuario (si lo hay) | `target_user_id`, `target_display_name` (instantánea), `target_role_at_time`, `target_pseudonym` | `target_user_id`, `target_display_name` → `null`; `target_pseudonym` → seudónimo; **`target_role_at_time` se conserva** |
| Detalle | `change_summary` (estructurado), `reason` (texto libre, opcional), `reason_redacted` | `change_summary` **se conserva**; `reason` según §13.3 |

Reglas de contenido, aplicadas **al escribir** (privacidad por diseño, para que seudonimizar nunca tenga que interpretar contenido):

1. **Nunca** se guardan secretos, email, username, identidad o datos de Last.fm, ni `UserPrivateState` (likes, historial, playlists…).
2. `change_summary` es **estructurado** y describe campos personales solo como hecho, nunca como valor: `{"field": "email", "changed": true}`, no el email anterior ni el nuevo. Los valores de roles, identificadores de permiso y ajustes de instancia sí se registran.
3. Un usuario solo aparece en una entrada como **actor** o como **objetivo usuario**. Si una acción afecta a varios usuarios (p. ej. una cancelación administrativa con N solicitantes), el objetivo es el recurso (el job) y el resumen lleva **cuántos** usuarios se vieron afectados, no quiénes. Así ningún identificador de usuario queda escondido en un campo que la seudonimización no conozca.
4. `reason` está acotado en longitud y el cliente advierte de que no debe contener datos personales.
5. Restricción de fila: `actor_user_id` y `actor_pseudonym` no pueden ser ambos no nulos; ídem para el objetivo.

#### 13.2 Tombstone de usuario eliminado

`user_tombstone`:

| Campo | Contenido |
|---|---|
| `id` | identificador propio del tombstone |
| `subject_digest` | `HMAC-SHA256(k_tombstone, user_id)`, **único** |
| `digest_key_version` | versión de `k_tombstone` usada (§10) |
| `pseudonym` | `deleted-user:<id>`, donde `<id>` son **128 bits de un CSPRNG** codificados en base32 (Crockford); **único** |
| `deleted_at` | momento de la eliminación |

No contiene `user_id` en claro, nombre, email, username, rol, identidad de Last.fm ni ningún otro dato personal. El tombstone es el **único** lugar donde vive el vínculo "usuario eliminado → seudónimo", y ese vínculo solo puede recorrerse **en un sentido y con la clave**: dado un `user_id` (que solo existe ya en un backup anterior) y `k_tombstone`, se encuentra el seudónimo; dado el seudónimo, no hay forma de obtener el `user_id`.

El tombstone lo usa también D-86 para reaplicar el borrado del `UserPrivateState` tras restaurar; su almacenamiento, su vida y su disponibilidad frente a la restauración los fija ADR-0004 (§13.4, requisito 1).

#### 13.3 Operación `pseudonymize_audit(tombstone)`

Entrada: un tombstone. Pasos, en una transacción:

1. **Resolver el `user_id` transitorio.** En el borrado normal (§3) es el usuario que se está eliminando. En una reaplicación (§13.4), se recorren los `user_id` distintos no nulos presentes en `audit_event.actor_user_id`, `audit_event.target_user_id` y en la tabla de usuarios restaurada, se calcula `HMAC-SHA256(k_tombstone[digest_key_version], user_id)` y se toman los que coinciden con `subject_digest`. El `user_id` resultante **solo vive en memoria** durante la operación.
2. **Actor**: en las filas con `actor_user_id = u`: `actor_user_id = null`, `actor_display_name = null`, `actor_session_id = null`, `actor_pseudonym = tombstone.pseudonym`. `reason` se **conserva**: es la justificación de una acción administrativa y forma parte del rastro que D-85 protege.
3. **Objetivo**: en las filas con `target_user_id = u`: `target_user_id = null`, `target_display_name = null`, `target_pseudonym = tombstone.pseudonym`, y además `reason = null`, `reason_redacted = true`, porque un texto libre **sobre** la persona eliminada es donde con más probabilidad hay datos personales suyos. Si una fila tiene al mismo usuario como actor y objetivo (p. ej. cambio de su propia contraseña), se aplican ambas reglas.
4. **Se conservan** `action`, `resource_type`, `resource_id`, `occurred_at`, `outcome`, `actor_role_at_time`, `target_role_at_time` y `change_summary`. Resultado legible: "`deleted-user:7Q…` (rol en ese momento: admin) ejecutó `users.delete` sobre `deleted-user:K3…` (rol: listener) el 2026-10-02, `succeeded`".
5. **Nunca** se inserta ni se borra ninguna fila de auditoría: solo se anulan campos de identidad y se rellena el seudónimo.

**Obtención del tombstone en el borrado normal** (§3), en la misma transacción que la eliminación: `INSERT … ON CONFLICT (subject_digest) DO NOTHING` seguido de lectura. Si ya existía (por ejemplo, un usuario resucitado por una restauración y eliminado de nuevo), **se reutiliza su seudónimo**; el seudónimo solo se genera la primera vez. Orden dentro de la transacción: escribir la entrada `users.delete` (con el usuario como objetivo) → obtener o crear el tombstone → `pseudonymize_audit` → borrar `UserPrivateState` y la fila del usuario. Las columnas `actor_user_id` y `target_user_id` referencian a usuarios con `ON DELETE RESTRICT`: si la seudonimización no se hubiera ejecutado, **el borrado del usuario falla** en lugar de dejar referencias colgantes o, peor, borrar auditoría en cascada.

**Propiedades garantizadas:**

- **Idempotente.** Tras aplicarla, ninguna fila tiene `actor_user_id = u` ni `target_user_id = u`, así que una segunda aplicación no encuentra filas y no cambia nada. Los valores escritos (`null` y el seudónimo del tombstone) no dependen de cuántas veces se ejecute.
- **Seudónimo estable.** La operación **nunca genera** seudónimos: los lee del tombstone, que se crea una sola vez por `subject_digest` (restricción única). Todas las entradas de un usuario eliminado, incluidas las reseudonimizadas tras una restauración, llevan el mismo valor.
- **No derivable.** El seudónimo es aleatorio e independiente del `user_id`; no hay función que lo calcule a partir de él. El `subject_digest` usa una clave derivada de la clave maestra, así que no es forzable sin ella, y los `user_id` de usuarios eliminados ya no existen en la base de datos viva.

#### 13.4 Reaplicación tras restaurar un backup (D-86)

Restaurar un volcado anterior a una eliminación devuelve las filas de auditoría **con la identidad real**. La reconciliación de ADR-0004 (D-86) reaplica, por cada tombstone, el borrado del `UserPrivateState` **y** `pseudonymize_audit(tombstone)`, que por §13.3 es seguro repetir cualquier número de veces y reproduce exactamente los mismos seudónimos. Requisitos que este ADR impone a esa reconciliación:

1. **Los tombstones deben estar disponibles aunque el volcado restaurado sea anterior a ellos.** Si solo vivieran dentro del mismo volcado, restaurar un backup antiguo los perdería y la reaplicación sería imposible. Dónde y cómo se conservan lo decide ADR-0004.
2. **Se ejecuta antes de servir tráfico.** Hasta que termine, el servidor no atiende peticiones autenticadas; en particular, `audit.read` no puede exponer identidades restauradas.
3. **Falla cerrada.** Si falta la versión de `k_tombstone` que un tombstone necesita (clave maestra perdida o llavero incompleto), la reconciliación **no** da la restauración por buena: el servidor no arranca y lo informa con un mensaje claro. La recuperación es manual y queda documentada con el procedimiento de backup.
4. Tras reseudonimizar se aplica la retención (§13.5): las filas restauradas que ya habían caducado se purgan.

#### 13.5 Retención propia

- Ajuste de instancia `audit.retention_days`. **Propuesta** de valor inicial: **730 días**, con un **mínimo duro propuesto de 180 días** por debajo del cual el servidor rechaza el valor. Ambos pendientes de calibración ("Qué queda abierto" 7).
- Cambiarlo exige `server.settings.manage`, reautenticación reciente (§8) y queda auditado.
- **Acortar la retención nunca acorta la vida de entradas ya escritas.** Cada entrada guarda `retention_days_at_insert`; una entrada caduca cuando `now() > occurred_at + max(retention_days_at_insert, audit.retention_days)`. Alargar la retención sí alarga la vida de todas. Así un administrador no puede usar el ajuste para borrar su propio rastro reciente.
- **Al caducar**, un trabajo de mantenimiento **borra físicamente** las entradas vencidas, en lotes, y escribe una única entrada `audit.retention.purged` (actor `system`) con el número de filas y el intervalo de fechas, sin identidades. No se seudonimiza ni se archiva nada adicional.
- La caducidad de las entradas **no** borra los tombstones: su vida depende de D-86 y de la vida de los backups (ADR-0004), no de la auditoría.
- **Eventos de seguridad (2026-09-15, cierra el pendiente 7 de ADR-0009):** `security.refresh_reuse_detected` —revocación de una familia de sesiones por reutilización de un refresh token (D-26)— **se registra como entrada de auditoría**, con actor `system` y el usuario afectado como sujeto; se seudonimiza como cualquier otra entrada al eliminar la cuenta (§13.1) y sigue esta misma retención. `system.notice` **no** es un registro de auditoría: es un aviso informativo del canal de eventos, y su retención es la del outbox de ADR-0009 §5.

#### 13.6 Integridad y lectura

- **Append-only por la API**: no existe ningún endpoint para editar ni borrar entradas, **tampoco para el Owner**. La única modificación es `pseudonymize_audit` y la única eliminación es la purga por retención, ambas internas.
- **Refuerzo en base de datos**: un disparador rechaza cualquier `UPDATE` que no sea la transición de §13.3 (identidad → `null` + seudónimo; `reason` → `null` con `reason_redacted = true`), incluida la inversa (poner identidad en una fila ya seudonimizada), y cualquier `DELETE` de una entrada no caducada según §13.5. La cuenta de base de datos de la aplicación no tiene privilegios para desactivar disparadores; la separación concreta de roles de base de datos la fija ADR-0004. Quien administra el host o la base de datos con privilegios de superusuario queda fuera de este modelo de amenaza: la garantía es frente a la API y frente a la aplicación, no frente al operador de la máquina.
- **Eliminar una cuenta no toca el rastro**: por cualquier vía por la que se elimine una cuenta, sus entradas se seudonimizan y permanecen hasta su caducidad por retención. Junto con D-24 (siempre exactamente un Owner activo; el Owner no se elimina sin transferir; un Admin solo lo elimina el Owner, §2), ningún actor puede hacer desaparecer sus acciones administrativas eliminando su cuenta.
- **Lectura**: exige **`audit.read`** (Admin y Owner, §1), comprobado en el servidor por petición. Se leen todas las entradas, incluidas las de otros Admins y las del Owner. La API es de solo lectura, paginada y filtrable por acción, recurso, intervalo de fechas y actor (usuario existente o seudónimo); la ruta concreta la fija ADR-0011. **No existe ninguna operación que resuelva un seudónimo** a un usuario.

### Reconciliación tras restaurar: credenciales, sesiones e invitaciones (D-88 a D-94)

**Emisión atómica al journal (D-88).** Cada operación de seguridad —eliminar, desactivar, reactivar, cambiar rol, transferir Owner, cambiar contraseña o credencial, desvincular una cuenta externa— escribe su entrada en el **Security Reconciliation Journal (ADR-0004)** **en la misma transacción** que el cambio. Si falla una, falla la otra. El journal **nunca** guarda hashes de contraseña ni secretos.

**Estado `CREDENTIAL_RESET_REQUIRED` (D-88).** La cuenta queda con el **login por contraseña bloqueado**. La reconciliación lo activa para cada `credential_changed` cuya `security_sequence` sea posterior al punto del backup y cuyo sujeto exista en la base restaurada. Es obligatorio, no cosmético: **el backup contiene el hash de la contraseña antigua**, así que avisar al usuario no bastaría, porque esa credencial volvería a ser utilizable. Solo se sale del estado tras un reset seguro; las sesiones ya están revocadas (D-89).

**Recuperación de acceso sin email (D-88).** Melora v1 no tiene SMTP (D-06), así que ninguno de estos flujos depende del correo:

- **Listener:** un usuario con `users.manage` genera un **token de reset de un solo uso**, de caducidad corta y guardado **solo como hash**, que entrega **fuera de banda**. Exige **reautenticación reciente** de quien lo genera (§8) y queda auditado.
- **Admin:** solo lo autoriza el **Owner**, coherente con D-24, donde un Admin no gestiona a otros Admins.
- **Owner:** no hay nadie por encima que pueda autorizarlo. Se resuelve con un **procedimiento de emergencia a nivel de host** (*break-glass*): lo ejecuta el operador con acceso al servidor y al keyring, **nunca se expone por la API**, es de un solo uso, exige confirmación explícita y queda auditado con actor `system` y marca `break_glass`. **No contradice D-06:** el `.env` sigue sin poder resetear al Owner; esto es una acción de operador separada, explícita y auditada. **Pendiente de confirmación del owner.**
- **Caso límite que obliga a lo anterior:** si tras una restauración el **único Owner** queda en `CREDENTIAL_RESET_REQUIRED`, el break-glass es la **única** vía de entrada. Por eso no puede depender de una sesión previa ni de un endpoint autenticado.

**Revocación total de sesiones (D-89).** Al restaurar se revocan **todas**: sesiones de acceso, familias de refresh tokens y sesiones de "Remember this device". El mecanismo es directo porque los access tokens son **opacos y se validan contra la base** (§5): la fase 4 de la reconciliación **elimina todas las filas de sesión y de familia de refresh** de la base restaurada antes de que exista API. No queda ningún token autoportante que siga siendo válido por su cuenta, no hace falta rotar material de firma, y la caché invalidada por `LISTEN/NOTIFY` todavía no existe porque ningún proceso `api` ha arrancado.

**Invitaciones (D-92).** Al eliminar un usuario se eliminan **todas** sus invitaciones, no solo las pendientes: tanto las que creó como aquella con la que se registró. Las **terminales** —usadas, caducadas o revocadas— se retienen **30 días**. La información administrativa permanece en la auditoría seudonimizada (§13); las filas de invitación no son el registro de auditoría.

**Auditoría de la propia reconciliación.** La reconciliación **no escribe un `users.delete` por cada usuario** resucitado y vuelto a eliminar: eso falsearía el registro, atribuyendo a alguien acciones que nadie realizó. Escribe **una entrada por ejecución**, con actor `system`, tipo `restore.reconciliation.completed`, los contadores por tipo de evento reaplicado y el rango de `security_sequence` cubierto, más una entrada por cada fallo. La **seudonimización reaplicada no genera entradas nuevas**, porque es idempotente.

**Keyring (D-91), que precisa el §10.** Persistente, **gestionado por el operador** y **excluido de los backups y restauraciones de Melora**; debe sobrevivir a reinicios, a la recreación del contenedor y a actualizaciones. **La ruta por defecto no puede estar dentro de los datos que Melora respalda.** Un keyring ausente en un arranque que **no** sea el primero ⇒ **fallo cerrado**. **Nunca se destruye una versión de clave** que siga siendo necesaria para descifrar un backup restaurable o para validar el journal y su checkpoint (D-90).

**Restauración histórica (D-93).** Las identidades potencialmente afectadas quedan **deshabilitadas o pendientes de revisión** hasta que el operador confirme explícitamente su reactivación. Ningún antiguo Admin u Owner recupera acceso de forma automática, y se valida **exactamente un Owner** antes de abrir tráfico.

## Rationale

- El token opaco con caché invalidada por `NOTIFY` da lo que D-24, D-26 y D-28 piden de verdad —revocación **real** e inmediata— sin introducir claves de firma ni las trampas clásicas de JWT. En una instancia de decenas de usuarios, el coste es irrelevante.
- Argon2id con 64 MiB es la recomendación vigente y encaja con el hardware modesto del self-hosting; el rehash en línea permite endurecerlo con el tiempo sin tocar a los usuarios.
- La rotación con familia y la detección de reutilización son inútiles si un corte de red las dispara a diario: la ventana de gracia de 10 s es lo que hace que la medida de seguridad sobreviva al uso real.
- **Identificadores de permiso desligados de la UI** (D-77) es lo que permite rediseñar pantallas sin tocar el modelo de permisos ni provocar una mayor de API. Un catálogo que nombra botones envejece con el diseño; uno que nombra acciones sobre datos, no.
- **`permissions[]` frente a `server_features[]`** (D-87): dos alcances distintos —lo que puede hacer este usuario y lo que soporta esta instancia— con dos nombres que no se pueden confundir y sin una tercera taxonomía intermedia.
- Consolidar permisos que siempre se conceden juntos reduce la superficie de error sin perder mínimo privilegio: lo destructivo (`users.delete`, `media.delete`) y lo exclusivo del Owner siguen separados.
- El ticket firmado resuelve la tensión §0.1-4 por sus dos causas reales a la vez —la duración del access token y el transporte de cabeceras en componentes nativos— y, al ir ligado a la sesión, no crea una segunda credencial fuera de control.
- Derivar subclaves por propósito con AAD ligada a la fila convierte un descuido de copia de datos en un fallo de descifrado, no en una fuga silenciosa.
- Negarse a arrancar sin Owner es más seguro que un asistente de configuración público, que es un patrón conocido de toma de control de instancias recién desplegadas.
- **Seudónimo aleatorio guardado en el tombstone y localizado por digest con clave** es la combinación mínima que cumple a la vez las cuatro exigencias de D-85/D-86: no derivable del `user_id`, estable por usuario, reaplicable tras restaurar e idempotente. Cualquier seudónimo calculado a partir del `user_id` sería forzable; cualquiera generado en cada aplicación dejaría de ser estable.
- **Privacidad al escribir, no al borrar**: como el resumen nunca guarda valores de campos personales y los usuarios solo aparecen en columnas conocidas, seudonimizar es anular columnas, no interpretar texto ni JSON.
- **Retención que no se puede acortar hacia atrás**: sin esa regla, D-85 se esquivaría cambiando un ajuste en lugar de borrando una cuenta.

## Consequences

### Positive
- Revocación efectiva en menos de un segundo para desactivación, cierre de sesión y cambios de permisos.
- Las invariantes de D-24 más delicadas (un único Owner) son restricciones de base de datos, no comprobaciones olvidables.
- El catálogo de permisos tiene nombres estables que el contrato de API puede congelar sin miedo a que un rediseño de la UI los invalide.
- Un único punto de custodia de secretos, con separación instancia/usuario exigida por D-29.
- Imágenes y audio quedan autenticados sin renunciar a la caché del cliente ni romper el `seek`.
- Ningún endpoint público revela información del catálogo ni permite enumerar usuarios.
- El modelo de sesión es genérico y admite un cliente de TV sin cambios (D-07).
- La auditoría sobrevive a la eliminación de cuentas sin conservar datos personales, y la secuencia de acciones de un usuario eliminado sigue siendo legible bajo un único seudónimo.
- Restaurar un backup no resucita identidades en la auditoría, siempre que se cumplan los requisitos de §13.4.

### Negative / trade-offs
- El renombrado de D-77 obliga a propagar nombres en ADR-0005, ADR-0009 y ADR-0011 y, más adelante, a mantener la disciplina de no renombrar nunca dentro de una mayor. D-87 añade la propagación del campo `permissions[]` a ADR-0011.
- Consolidar `downloads.cancel-own`/`prioritize-own`/`retry-own` en `downloads.manage.own` impide, sin un cambio de catálogo, conceder solo "cancelar" y no "reintentar".
- La caché de sesiones en proceso es estado que hay que invalidar bien; un fallo de `NOTIFY` retrasaría una revocación hasta la recarga periódica.
- Los tickets aparecen en la URL: si un usuario comparte una URL, comparte acceso a **ese** recurso hasta que expire o se cierre su sesión.
- 64 MiB por verificación de contraseña son memoria y CPU reales; un pico de logins simultáneos se nota, y hay que acotar la concurrencia de verificación.
- La ventana de gracia del refresh debilita ligeramente la detección de reutilización.
- Sin SMTP no hay recuperación de contraseña autónoma: dependerá de un administrador, con el riesgo de que el Owner se quede fuera de su propia instancia.
- El llavero de claves añade un artefacto operativo más que respaldar, separado de la base de datos; y las versiones de `k_tombstone` referenciadas por tombstones **no pueden retirarse**.
- **Perder la clave maestra** impide reseudonimizar automáticamente tras restaurar un backup anterior a una eliminación; la reconciliación falla cerrada y exige intervención manual.
- La seudonimización no es anonimización: quien tenga a la vez un backup anterior al borrado, los tombstones y la clave maestra puede volver a enlazar seudónimo e identidad. Es inherente a exigir reaplicación desde backup.
- El texto libre `reason` de entradas en las que el usuario eliminado **no** es el objetivo puede mencionar a esa persona y no se detecta; se mitiga con la advertencia en el cliente y la longitud acotada, no se elimina.
- Los contadores de rate limiting en memoria son aproximados con varios procesos.

## Qué queda abierto

1. **Recuperación de contraseña** (UI-Q37, residuo de D-06) y, con ella, si se añade SMTP y qué pasa si el Owner pierde su contraseña. Mientras tanto, el reseteo lo hace otro administrador con `users.manage`. D-75 deja claro que en v1 no hay email.
2. **Canal de entrega de invitaciones** (enlace o código) y si existe un ajuste para abrir el **registro público** (residuo de D-06).
3. **Segundo factor** (UI-Q36): fuera de v1; el enganche es §8.
4. **Emparejamiento seguro de dispositivos** más allá del QR con solo la URL (D-27, explícitamente fuera de v1).
5. ~~Nombres definitivos de las capabilities~~ — **cerrado por D-77** (§1 y §1.1); el nombre del campo, **`permissions[]`**, lo cierra D-87. Queda solo la propagación mecánica a ADR-0005, ADR-0009 y ADR-0011.
6. **Valores finales** de TTL de access, refresh, tope absoluto de sesión, ventana de gracia y límites de rate limiting, a calibrar con uso real.
7. ~~Retención de la auditoría y de los eventos de seguridad~~ — **mecanismo cerrado por D-85** (§13.5). Quedan por calibrar los valores propuestos (730 días por defecto, mínimo duro de 180).
8. **Certificados propios o CA privada importada** (previsto por D-48) y su gestión en el cliente.
9. **Rotación de la clave maestra**: procedimiento documentado aquí, herramienta de mantenimiento pendiente de implementación.
10. **Permisos de personalización**, si ADR-0014 introduce operaciones administrativas propias (regenerar mixes, ajustar umbrales): se nombrarán con el criterio del §1.
11. **Almacenamiento de los tombstones frente a la restauración** (§13.4, requisito 1) y separación de roles de base de datos para los disparadores de §13.6: los fija ADR-0004.
12. **Procedimiento manual** de reseudonimización cuando la reconciliación falla cerrada por falta de clave (§13.4, requisito 3).

## Validation / revisit trigger

Se revisa esta decisión si:
- aparece un cliente web con cookies, que reintroduciría CSRF y probablemente cambiaría el formato de token;
- el número de procesos `api` o de usuarios crece hasta que la caché de sesiones o los contadores en memoria dejen de ser fiables;
- se detecta que los tickets de media se comparten o se filtran en la práctica, lo que obligaría a acortar TTL o a exigir cabecera;
- las pruebas en dispositivos reales demuestran que Android y Windows propagan cabeceras de forma fiable en **todas** las rutas de imagen y audio, lo que permitiría simplificar y eliminar los tickets;
- el coste de Argon2id resulta inasumible en el hardware objetivo (habría que bajar `m` y documentarlo, nunca cambiar a un KDF más débil sin registro);
- **aparece la necesidad real de conceder por separado alguna acción consolidada en §1.1**, lo que exigiría ampliar el catálogo de forma aditiva (nunca renombrando dentro de una mayor);
- **alguien propone un identificador de permiso con nombre de pantalla o de botón**: es el síntoma de que el catálogo se está acoplando a la UI y D-77 lo prohíbe;
- **alguien propone un campo `capabilities[]` o `features[]`** en la API, o usar `server_features[]` para autorizar: D-87 lo prohíbe;
- **una entrada de auditoría necesita guardar un identificador de usuario fuera de las columnas de actor u objetivo**, o el valor de un campo personal: rompería la premisa de §13.1 y obligaría a rediseñar la seudonimización;
- una prueba de restauración demuestra que una fila de auditoría conserva identidad real tras la reconciliación, o que un mismo usuario eliminado recibe dos seudónimos distintos;
- aparece una obligación legal de conservación o de borrado de auditoría distinta de la retención de §13.5;
- Last.fm cambia su protocolo de autorización, lo que afectaría al §12 pero no al resto;
- la falsa detección de reutilización de refresh aparece en producción pese a la ventana de gracia.

## Enmienda de M27 a §9 (2026-10-25): el ticket de artwork

Fuente: `docs/specifications/m27-artwork.md` §1.7, §1.8, §2.1 y §4 ([DA-1]); tabla de §4, fila «0006
§9»; aprobada por el owner en **D-248**. Recoge las condiciones Aud-C7 y Aud-C8 de la auditoría de
diseño (`docs/quality/m27-design-audit.md`). Prevalece sobre las reglas 1, 2, 5 y 13 del §9 en lo que
se cita; el resto del §9 no cambia.

**Por qué.** M27 incrusta **un ticket por fila** en el objeto `artwork`, con el perfil como plantilla
(`…/{profile}?ticket=…`): los perfiles P1-P5 son versiones de **la misma** imagen, quien puede ver una
puede ver todas, y firmar cinco tickets por fila multiplicaría por cinco el peso de las listas
(ADR-0011, enmienda de M27 al §7). Pero la firma actual cubre `prf` (regla 5) y la verificación tiene un
motivo `PROFILE_MISMATCH`, así que hace falta una excepción **escrita y estrecha**.

- **`prf="*"` para artwork, y sólo para artwork.** `mint_artwork_ticket(user_id, session_id,
  artwork_id, now)` **no recibe perfil**: emite `res=artwork`, `rid=artwork_id`, TTL de **24 h** (la
  regla 3 no cambia) y `prf` igual a la constante `"*"`. `mint_audio_ticket` **rechaza**
  `profile == "*"`.
- **La excepción depende de la ruta, nunca del token.** En `verify_media_ticket`:
  - la comprobación de `res` contra el recurso esperado sigue siendo **incondicional** y va **primero**;
  - la excepción `prf="*"` se acepta sólo si `expected_resource == ARTWORK`, que lo fija **la ruta**;
    nunca depende de `claims.resource`, del perfil esperado ni de la consulta;
  - **ningún comparador compartido** trata `"*"` como comodín: la excepción vive en una sola rama.
  Así un ticket de audio con `"*"` se rechaza, y uno de carátula presentado en la ruta de audio da
  `RESOURCE_KIND_MISMATCH`. La regla 5 sigue valiendo en lo que importa: un ticket de una imagen no sirve
  para otra (`rid`) ni para bajar audio (`res`).
- **La regla 1 se mantiene.** El ticket sigue siendo de **un** recurso (`rid = artwork_id`) y **un**
  usuario y sesión: el comodín cubre los perfiles de esa carátula, no «todo el artwork». En la ruta de
  bytes se autoriza contra el `artwork_id` **pedido** y, después, se sigue el alias del colapso por hash
  un salto (ADR-0007, enmienda de M27 al §1).
- **Orden de comprobación en la ruta (Aud-C8):** `profile` en el conjunto cerrado y `artwork_id` UUID
  se validan **antes** que el ticket y sin tocar disco; si no, `404`.
- **Sesión viva en cada petición, sin `playback.use` (Aud-C7).** Con ticket, la sesión se comprueba viva
  en **cada** petición con `session_liveness`, sin caché (si algún día hace falta, de segundos y con
  invalidación al cerrar sesión), para que un ticket de 24 h no sobreviva al cierre de sesión (regla 2).
  La regla 13 (D-121), que añade la comprobación de `playback.use` por petición, es del **audio**: la
  carátula exige **sesión**, no ese permiso, igual que la renovación de tickets con `kind: "artwork"`.
  La guarda `authorize_artwork_request` se registra en las mismas puertas que `authorize_audio_request`,
  y la prueba de arquitectura AT-6 pasa de una guarda a un **conjunto** de guardas.
- **Con `Authorization: Bearer`** (regla 7), la respuesta lleva `max-age=86400`; con ticket,
  `max-age` = lo que le queda al ticket (ADR-0007, enmienda de M27 al §9).
- **Ids desconocidos:** la renovación y la ruta de bytes los tratan igual que una carátula `pending`, sin
  revelar que no existen (L1); y los `artwork_id` son aleatorios, no derivables de la URL de origen
  (R-M2).
- **La regla 12 se aplica igual:** `ticket=` se redacta en los registros, también en la ruta de artwork.
- `mosaic` sigue como estaba: llega con los mosaicos (M28).
