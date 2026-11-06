# M24a — Inventario de descubrimiento: administración de usuarios y cuenta propia

Fecha: 2026-11-06. Agente: product-discovery. Alcance: D-327 (`open-questions.md`:4702-4716).
Sólo inventario: no diseña ni implementa. No se ha leído código; lo que dependa del código va
marcado **[A VERIFICAR]**.

Convenciones:
- **O** = observado (en prototipo o en documento), **I** = inferido, **?** = desconocido.
- `M:Lnnn` = `Melora UI-UX Design/Melora App.dc.html`; `D:Lnnn` = `Melora App Desktop.dc.html`.
- Clasificación: `clear`, `ambiguous`, `missing backend contract`, `future`, `unsupported/unknown`.
- Columna **diseño**: `diseñado` / `parcial` / `no diseñado`. Se añade porque M24a es el caso
  invertido: casi todos los contratos de servidor están decididos (ADR-0006 §1-§8, ADR-0011
  §6 y §«Reset de credenciales») y casi ninguna pantalla existe. `clear` sin esta columna
  engañaría a quien especifique el cliente.

Fuentes leídas: prototipos (tramos M:L460-520, M:L929-965, M:L1200-1281, M:L1455-1491,
D:L612-661, D:L864-903), `feature-matrix.md` (CAP-093…121), `client-capability-matrix.md`:49-63,
`open-questions.md` (D-05, D-06, D-20, D-24, D-28, D-46, D-104, D-105, D-168…D-173, D-327,
UI-Q16/19/30/31/35/36/37/59/61), ADR-0006 §1-§8 y §«Reconciliación», ADR-0011 §6 y
§«Reset de credenciales», ADR-0009 (evento `account.permissions_changed`),
`m5-bootstrap-permissions.md`, `m5b-security-foundations.md`, `m4-sessions.md` (endpoints),
`improvements.md` §25.2, `implementation-plan.md`:136.

---

## 1. Pantallas y acciones del prototipo

### 1.1 Móvil

| # | Pantalla / acción | Qué muestra (O) | Qué hace en el prototipo (O) | Permiso que implica (ADR-0006 §1) | HTML |
|---|---|---|---|---|---|
| P1 | Perfil → bloque «Server administration» (badge Admin) | Título, subtítulo «You manage music.melora.io. These controls affect every account on the server.», 5 filas: Users and access («4 accounts · 1 invite pending»), Server download queue, Library and scanning, Storage and backups, Download sources | Visible si la prop `isAdmin` (por defecto `true`); cada fila abre su subvista | Puerta de presentación en cliente: `users.read ∥ server.settings.read ∥ downloads.queue.read` (m5 §8.5). Sólo la primera fila es M24a | M:L485-507, M:L961-965, M:L1466-1473 |
| P2 | Subvista `admUsers` «Users and access» | Lead «Accounts that can sign in to music.melora.io.»; stats «accounts 4» / «Invited 1»; 4 filas con iniciales, nombre, email y etiqueta: joel **Owner**, marta **Admin**, luis **Listener**, ana **Invited** | Tocar una fila: sólo toast con el nombre (`tagRow → this.say(label)`). No hay detalle de usuario | `users.read` para listar | M:L948, M:L953, M:L1269-1277 |
| P3 | Acción «Invite a user» (botón degradado al pie de `admUsers`) | Botón | Sólo toast | `invitations.manage`; el rol ofrecible acotado por §2/§7 (Admin sólo si Owner) | M:L953, M:L1278 |
| P4 | Perfil → cabecera | Avatar, «joel», «Listener since 2023 · 12,480 tracks» | Estática | `profile.manage.own` (lectura propia) | M:L460-470, M:L929 |
| P5 | Perfil → «Edit profile» | Avatar «Change» («PNG or JPG, up to 2 MB»), Display name «joel», About you «Add», toggle «Visible to other accounts» | Toasts; toggle local | `profile.manage.own` | M:L934, M:L941, M:L960, M:L1210-1217 |
| P6 | Perfil → «Account and security» (subtítulo «Password, sessions, sign-in history») | Sección Sign-in: «Change password», «Two-factor authentication · Off». Sección Active sessions: 3 filas (dispositivo, ciudad · cuándo, «Current») | Toasts | Sesión propia (ninguno del catálogo; `session-only`) | M:L935, M:L942, M:L1218-1227 |
| P7 | Acción «Sign out everywhere» (botón rojo) | Botón | Toast | Sesión propia | M:L1228 |
| P8 | Perfil → «Privacy» («Who sees your listening on this server») | Toggles «Share what I play» («Other accounts see your activity»), «Keep listening history», «Use my history for recommendations» | Toggles locales | `profile.manage.own` / preferencias | M:L938, M:L945, M:L1247-1253 |
| P9 | Acción «Clear my history» (botón rojo) | Botón | Toast | `library.manage.own` (I) | M:L945, M:L1254 |
| P10 | Ajustes/Perfil → «Sign out» | Botón | Navega a login | Sesión propia | M:L651, M:L1491 |
| P11 | Biblioteca → «History · Last 30 days» | Fila | Navega a historial | `library.read` | M:L1459 |
| P12 | Registro por invitación / aceptar invitación / recuperar contraseña | **No existe** en el prototipo (búsqueda de forgot/sign up/register/join/invitation code sin resultados) | — | Público: `POST /auth/register`, `POST /invitations/preview` (ADR-0011 §6) | — (CAP-121) |
| P13 | Detalle de usuario y acciones administrativas: desactivar/reactivar, eliminar, cambiar rol, reset de credencial, revocar invitación, reenviar/copiar invitación, transferir Owner | **No existe** | — | `users.manage`, `users.delete`, `users.roles.assign`, `users.roles.assign.admin`, `invitations.manage`, `owner.transfer` | — |
| P14 | Formulario de invitación (rol inicial, caducidad, usos, entrega del enlace/código) | **No existe** | — | `invitations.manage` | — |
| P15 | Auditoría (`audit.read`) | **No existe** | — | `audit.read` | — |
| P16 | Borrar mi propia cuenta | **No existe** | — | ? (no hay permiso en el catálogo para auto-borrado) | — |

### 1.2 Escritorio

| # | Pantalla / acción | Qué muestra (O) | Qué hace (O) | Permiso | HTML |
|---|---|---|---|---|---|
| E1 | Settings → tarjeta de perfil | Avatar «J», «joel», «Listener since 2023 · music.melora.io», stats del servidor (pistas, álbumes, disco) | Estática | `profile.manage.own`; stats → `server.settings.read` (m5 §8.5) | D:L617-631, D:L876 |
| E2 | Settings → grupos Playback/Downloads/Desktop/Server | Ver CAP-101…104 | Toggles/toasts | Fuera de M24a | D:L633-657, D:L1185-1188 |
| E3 | Settings → «Sign out» | Botón | Navega a login | Sesión propia | D:L659 |
| E4 | Administración, Usuarios, Invitaciones | **No existe** en el prototipo | — | — | — |
| E5 | Cuenta y seguridad, Privacidad, Editar perfil | **No existe** en el prototipo | — | — | — |

**Hallazgo (O):** el escritorio no tiene ninguna superficie de administración ni de cuenta.
D-20 fija la **estructura** (Settings personales con Cuenta, Seguridad, Privacidad…; entrada
«Administración» propia en el sidebar, visible sólo con permisos), pero **nada está dibujado**.
Todo E4/E5 es `desconocido` en lo visual. m5 §8.5 dice que el cliente ya tiene un «grupo de
administración» en `desktop_settings_screen.dart:113-116` y que `/admin` en escritorio pinta
Ajustes (limitación 6) **[A VERIFICAR]**.

---

## 2. Lo que ya existe (sólo según especificaciones)

| Capacidad | Servidor | Cliente | Fuente |
|---|---|---|---|
| Catálogo de permisos y paquetes de rol | Resolución `rol ∪ grants⁺ \ grants⁻`; paquetes en código; `permissions_version` | Consume `permissions[]` de `/me/bootstrap`; `enum Role` sólo para pintar | m5 §2-§4, §8 |
| `user_permission_grant` (concesiones individuales) | Tabla existe; `melora_app` sólo `SELECT`; **sin escritor** | — | m5 §2.2, §2.4, limitación 3 |
| `canActOn(actor, target, action)` | Función de dominio **probada, sin llamador de producción** | Reglas duplicadas en memoria en `admin_controller.dart` (andamiaje con caducidad) **[A VERIFICAR]** | m5 §3.1, limitación 4 |
| Índice «exactamente un Owner activo» | Índice único parcial (ADR-0004 §1) **[A VERIFICAR que existe]** | — | ADR-0006 §2 |
| `/me/bootstrap` con `role` y `permissions[]` | Sí | Sí | m5 §4 |
| Pantalla de administración y puerta | — | `admin_screen.dart` con `RestrictedState`; tarjeta en perfil móvil y grupo en ajustes de escritorio; secciones `/admin/*` **vacías de contenido real**; lista de usuarios de atrezo **[A VERIFICAR]** | m5 §8.5, limitación 5 |
| Alta de usuario | `melora create-user` (CLI, Argon2id, actor `system`, `origin: console`) | — | m5 §9 paso 3b, m5b §11.5 |
| Invitaciones (modelo, endpoints) | Decidido en ADR-0006 §7 (hash 128 bits, `expires_at` 7 d, `max_uses` 1, consumo atómico); rutas públicas `POST /auth/register` y `POST /invitations/preview` en la lista cerrada de ADR-0011 §6. **¿Implementado?** **[A VERIFICAR]** — m5 §5.4 recortó la lista pública «a lo que existe», lo que sugiere que **no** | — | ADR-0006 §7, ADR-0011 §6, m5 §5.4 |
| Desactivar / reactivar | Decidido (ADR-0006 §3: revoca sesiones y refresh, datos intactos); no implementado (I) | — | ADR-0006 §3 |
| Eliminar usuario | **Existe código**: `user_deletion.py` recorre `USER_SCOPED_TABLES`; sólo funciona con `owner_database_url` porque `melora_app` no tiene `DELETE`; el docstring dice lo contrario; prueba `test_the_application_role_cannot_pseudonymize_at_all` protege contra devolver privilegios. Sin endpoint (I) **[A VERIFICAR]** | — | improvements §25.2, m5b §12.1 |
| `audit_event` + retención + `GET /admin/audit` | Sí (M5b). Escritores: refresh reuse, revocación de sesiones, `users.create`, purga, retención. **Faltan** rol, permisos, invitaciones (M24a) | Sin pantalla | m5b §3, §5, §8.6 |
| `user_tombstone`, `pseudonymize_audit` | Previstos en M5b; §11.6 dice que los pasos 4-5 seguían pendientes al escribirse **[A VERIFICAR]** estado real; la app ya no tiene `INSERT` en tombstone (0009) → hace falta `SECURITY DEFINER` | — | m5b §2.2, §11.6, §12 |
| Security Reconciliation Journal | **Nace en M24a** (D-104). Medio: JSONL autoritativo en `/data/instance/security-journal/journal.jsonl` + espejo transaccional `tombstone_journal_entry(generation PK, …)` y `deletion_generation`. Tipos decididos: `journal_initialized`, `user_deleted`, `tombstones_overridden`; los demás se definen con su operación (D-105) | — | D-104, D-105, m5b §2.3, ADR-0006 §«Reconciliación» |
| `app_user.credential_state` (`CREDENTIAL_RESET_REQUIRED`) | D-104 lo saca de M5b (su escritor es M25), pero m5b §2.4 y §6 paso 9 aún lo describen **[A VERIFICAR]** | — | D-104, m5b §2.4 |
| `POST /auth/reauth` (frescura 5 min) | Sí (M5b). Único llamador hoy: cambiar retención de auditoría | **[A VERIFICAR]** si hay UI de reautenticación | m5b §4 |
| Reset de credencial por admin | Contrato de forma: `POST /admin/users/{id}/credential-reset` (`users.manage` + reauth, token mostrado una vez) y `POST /auth/credential-reset/redeem` (público). No implementado (I). **Nota:** `redeem` **no** está en la lista pública cerrada de ADR-0011 §6 | — | ADR-0011 §«Reset…», ADR-0006 §«Reconciliación» |
| Break-glass del Owner | Sí, operador en host (D-101, D-106) | — | m5b P1 |
| Sesiones activas, cerrar una/otras/todas | Sí: `GET /me/sessions`, `DELETE /me/sessions/{id}`, `POST /me/sessions/revoke {others|all}`, `POST /auth/logout` | Account → Active sessions y «Sign out everywhere» cableados en M4 | m4 §7.3-7.5, §«cliente» L821-823 |
| Cambiar la propia contraseña | No existe (m3 lo difería; ADR-0006 §4 lo exige con contraseña actual y revocando las demás sesiones) | Fila «Change password» de atrezo **[A VERIFICAR]** | m3:126, ADR-0006 §4, §8 |
| Evento `account.permissions_changed` | Definido en ADR-0009 (cierra el stream); M19 existe; **¿se emite hoy?** **[A VERIFICAR]**. M24a sería su primer escritor | — | ADR-0009 L112, L210, L260 |
| Caché de sesiones con `LISTEN/NOTIFY` | **No existía** a M4/M5 (validación contra base). ¿Sigue igual? **[A VERIFICAR]** | — | m4 limitación 1, m5 limitación 2 |
| Historial | Se guarda entero, sin purga; History muestra 30 días; **no se puede borrar** | Privacy: «Private session» sustituye a «Keep listening history»; «Clear my history» retirado | D-168, D-169, D-171, m8-library §C11 |
| «Use my history for recommendations» | En servidor desde M23a | Interruptor contra servidor | m23a-signals §8 |
| «Share what I play», «Visible to other accounts» | Retirados (nada social en v1) | Retirados (I) **[A VERIFICAR]** | D-46 |
| 2FA | Fuera de v1; enganche en §8 | Fila «Off» (I) | ADR-0006 «Qué queda abierto» 3, UI-Q36 |

---

## 3. Clasificación de capacidades

| ID | Capacidad | Clasificación | Diseño | Nota |
|---|---|---|---|---|
| A-01 | Listar usuarios con rol y estado (móvil) | clear | parcial (M:L1269-1277) | Contrato de endpoint `GET /admin/users` no escrito (I); permiso claro (`users.read`) |
| A-02 | Listar usuarios (escritorio) | ambiguous | no diseñado | D-20 da la estructura, no la pantalla |
| A-03 | «Invited» mostrado como rol | ambiguous | diseñado (mal) | En ADR-0006 es estado de invitación (m5 limitación 8) |
| A-04 | Crear invitación (rol inicial acotado, caducidad, usos) | missing backend contract | no diseñado | Modelo decidido (ADR-0006 §7); falta endpoint y forma de respuesta |
| A-05 | Entregar invitación (enlace o código) | ambiguous | no diseñado | Residuo abierto de D-06 / ADR-0006 abierto 2 |
| A-06 | Listar y revocar invitaciones pendientes | missing backend contract | no diseñado | |
| A-07 | Aceptar invitación / registro (`/invitations/preview`, `/auth/register`) | missing backend contract | no diseñado | En la lista pública cerrada pero sin pantalla en ningún prototipo |
| A-08 | Email del invitado (fila «ana@melora.io · Invited») | ambiguous | parcial | El modelo de invitación de ADR-0006 §7 no tiene email |
| A-09 | Alta directa de usuario desde la app (sin invitación) | unsupported/unknown | no diseñado | Hoy sólo CLI |
| A-10 | Detalle de usuario | ambiguous | no diseñado | La fila sólo lanza un toast |
| A-11 | Desactivar / reactivar | clear (dominio) / missing backend contract (API) | no diseñado | ADR-0006 §3 |
| A-12 | Eliminar usuario (confirmación + reauth, tombstone, seudonimización, journal) | ambiguous | no diseñado | Código existe con defecto de privilegios (improvements §25.2) |
| A-13 | Cambiar rol Listener↔Admin | clear (dominio) / missing backend contract (API) | no diseñado | `users.roles.assign(.admin)`, revoca sesiones (ADR-0006 §5) |
| A-14 | Conceder/retirar permisos individuales (p. ej. `downloads.request`) | ambiguous | no diseñado | Tabla existe; ¿UI en v1? |
| A-15 | Transferir Owner | clear (dominio) / missing backend contract (API) | no diseñado | ADR-0006 §2: una transacción, reauth, revoca sesiones del nuevo Owner |
| A-16 | Reset de credencial de otro usuario (token fuera de banda) | clear (contrato de forma) | no diseñado | `redeem` falta en la lista pública de ADR-0011 §6 |
| A-17 | Canje del token de reset por el usuario | missing backend contract | no diseñado | Pantalla pública inexistente |
| A-18 | Security Reconciliation Journal + primer escritor (`user_deleted`) | clear (decisión) / ambiguous (estado real) | n/a | D-104/D-105; estado del espejo **[A VERIFICAR]** |
| A-19 | Tipos de journal para desactivar, reactivar, rol, transferencia, credencial | missing backend contract | n/a | D-105: se definen en el milestone de la operación, o sea aquí |
| A-20 | Journal para desvincular Last.fm (ya existe desde M21) | ambiguous | n/a | La operación existe y no escribe journal porque no existía |
| A-21 | Auditoría de rol, permisos e invitaciones | clear | n/a | m5b §3 los asigna a M24a |
| A-22 | Ver auditoría en la app (`audit.read`) | unsupported/unknown | no diseñado | Endpoint existe; ¿pantalla en M24a? |
| A-23 | Propagar cambio de rol/desactivación al cliente conectado | ambiguous | n/a | `account.permissions_changed` **[A VERIFICAR]** |
| C-01 | Cambiar la propia contraseña | ambiguous | parcial (fila) | Dos mecanismos: contraseña actual en el cuerpo (§4) vs. reauth ≤5 min (§8) |
| C-02 | Revocar las demás sesiones al cambiar contraseña | clear | n/a | ADR-0006 §4, D-28 |
| C-03 | Sesiones activas / cerrar una, otras, todas | clear | diseñado (móvil) | Hecho en M4; ciudad del prototipo retirada (D-28) |
| C-04 | Sesiones y cuenta en escritorio | ambiguous | no diseñado | |
| C-05 | Recuperar contraseña olvidada (autoservicio) | unsupported/unknown | no diseñado | Sin SMTP en v1 (D-06, D-75); sólo vía admin (A-16) |
| C-06 | 2FA | future | parcial (fila «Off») | UI-Q36; ¿fila deshabilitada u oculta? |
| C-07 | Cambiar el propio email | ambiguous | no diseñado | ADR-0006 §8 lo lista como crítico; no hay UI |
| C-08 | Borrar historial («Clear my history») | ambiguous — **conflicto** | diseñado y retirado | D-169/D-171 lo retiraron; D-327 lo reincluye |
| C-09 | Retención del historial | ambiguous — **conflicto** | n/a | D-168: sin purga |
| C-10 | «Keep listening history» | ambiguous — **conflicto** | sustituido | D-171 → Private session |
| C-11 | «Share what I play», «Visible to other accounts» | unsupported/unknown (retirado) | diseñado y retirado | D-46 |
| C-12 | «Use my history for recommendations» | clear | diseñado | Ya en servidor (M23a) |
| C-13 | Editar perfil (nombre, avatar, bio) | ambiguous | diseñado (móvil) | No está explícito en D-327 |
| C-14 | Borrar mi propia cuenta | unsupported/unknown | no diseñado | Sin permiso en el catálogo |
| C-15 | Cabecera «Listener since…» / stats | missing backend contract | diseñado | ¿Entra en M24a? |

**Recuento:**

- clear 6: A-01, A-16, A-21, C-02, C-03, C-12.
- ambiguous: 16 listadas (A-02, A-03, A-05, A-08, A-10, A-12, A-14, A-18, A-20, A-23, C-01, C-04, C-07, C-08, C-09, C-10). La nota de abajo dice 17 y 38 filas en total, así que falta una fila por identificar en la lista. [A VERIFICAR al especificar]
- missing backend contract 6: A-04, A-06, A-07, A-17, A-19, C-15.
- future 1: C-06.
- unsupported/unknown 5: A-09, A-22, C-05, C-11, C-14.
- mixtas «clear dominio / missing API» 3: A-11, A-13, A-15.

Nota: total 38 filas. Contando cada fila una vez por su primera etiqueta: clear 6, ambiguous 17,
missing backend contract 6, future 1, unsupported/unknown 5, mixtas 3. Diseño: sólo 5 filas
tienen diseño completo o casi (A-01 parcial, C-03, C-12, C-13, C-15); **ninguna de escritorio**.

---

## 4. Preguntas y ambigüedades

Marcas: **[SPOTIFY]** contrastar con Spotify; **[AUTOALOJADO]** contrastar con Jellyfin /
Navidrome / Plex. Sólo marcadas: la investigación es otra pieza.

### Bloqueantes

**Q-1 · El alcance de D-327 contradice decisiones aprobadas (datos, comportamiento).**
D-327.2 mete en M24a «borrar el historial y su retención» y «la privacidad». En M8 el owner
decidió lo contrario: el historial no se purga (D-168), no se puede borrar (D-169), «Clear my
history» y «Keep listening history» se retiran a favor de «Private session» (D-171, D-172,
D-173), «Share what I play» y «Visible to other accounts» se retiran (D-46), y «Use my history»
ya está en el servidor (M23a). ¿D-327 reabre D-169/D-171, o la privacidad de M24a queda vacía y
la mención se retira? Por qué importa: cambia el esquema (purga, borrado en cascada de `listen`,
efecto en mixes y scrobbles) y una pantalla ya aprobada. **[SPOTIFY]** (borrado de historial y
ajustes de privacidad).

**Q-2 · No hay diseño de escritorio para nada de M24a (navegación).** D-20 fija dónde va
(Administración en el sidebar; Cuenta/Seguridad/Privacidad en Settings) pero no hay pantalla.
¿Se diseña adaptando el móvil, se hace una propuesta propia que el owner aprueba como
desviación, o M24a se entrega primero sólo en móvil? Por qué importa: la regla de fidelidad 1:1
con el HTML no tiene de dónde copiar.

**Q-3 · No hay pantallas para las acciones administrativas (navegación, permisos).** `admUsers`
es una lista y un botón. Faltan detalle de usuario, desactivar/reactivar, eliminar (con
confirmación y reauth), cambiar rol, reset de credencial (mostrar token una vez), revocar
invitación y transferir Owner. ¿Detalle a pantalla completa, hoja inferior o menú contextual
por fila? ¿Qué acciones se ven deshabilitadas frente a ocultas cuando `canActOn` las deniega
(p. ej. un Admin mirando a otro Admin)? **[AUTOALOJADO]**.

**Q-4 · Flujo de invitación de punta a punta (navegación, datos).** No hay formulario de
invitación ni pantalla de registro/aceptación en ningún prototipo, aunque `POST /auth/register`
y `/invitations/preview` están en la lista pública cerrada. Decidir: enlace o código (o ambos);
cómo se comparte sin SMTP (copiar, hoja de compartir del sistema, QR como D-27); si el enlace
abre la app (deep link) o se pega el código en la pantalla de conexión; qué datos pide el
registro (usuario, email, contraseña). Y el email: la fila «ana@melora.io · Invited» sugiere
que la invitación lleva email, pero el modelo de ADR-0006 §7 no lo tiene. **[AUTOALOJADO]**
(Jellyfin/Navidrome crean el usuario directamente; Plex invita por email).

**Q-5 · Eliminar usuario: privilegios del rol de la app (técnica, datos).** `user_deletion.py`
ya existe y sólo funciona con la URL del rol propietario; `melora_app` no tiene `DELETE` sobre
`USER_SCOPED_TABLES` ni `INSERT` en `user_tombstone` (0009, a propósito). Opciones: función
`SECURITY DEFINER` (patrón de m5b §12.1) o concesiones por tabla / cascadas. Por qué importa:
es una superficie de seguridad y decide la migración; la prueba que vigila que no se devuelva
el privilegio debe seguir en rojo con el privilegio devuelto. Decidir en ADR.

**Q-6 · Cambiar la propia contraseña: qué prueba de identidad (técnica, comportamiento).**
ADR-0006 §4 dice «exige la contraseña actual»; §8 lo lista como operación crítica con
`reauth_at ≤ 5 min`. ¿La contraseña actual en el cuerpo cuenta como reautenticación, o el
cliente llama antes a `/auth/reauth`? ¿Tras cambiarla se revocan **las demás** sesiones (§4) y
la actual sigue viva? ¿Escribe journal `credential_changed`? **[SPOTIFY]**.

### No bloqueantes (pero deciden detalle de contrato o UI)

**Q-7 · ¿«Invited» es una fila de usuario o una sección de invitaciones?** El prototipo la pinta
como un rol más; en el modelo es estado de una invitación (m5 limitación 8). Afecta al recuento
«4 accounts · 1 invite pending».

**Q-8 · Alta directa desde la app.** Existe `melora create-user` por consola. ¿La UI de
administración ofrece crear un usuario con contraseña temporal, además de invitar?
**[AUTOALOJADO]**.

**Q-9 · Concesiones individuales en la UI.** `user_permission_grant` existe y D-35 nombra
`downloads.request` como retirable. ¿M24a expone esa concesión (p. ej. «puede pedir
descargas»), o sólo roles? Si sólo roles, la tabla sigue sin escritor.

**Q-10 · Reset de credencial ajeno: canje.** `POST /auth/credential-reset/redeem` es público
pero no figura en la lista cerrada de ADR-0011 §6 (la prueba de arquitectura lo rechazaría).
¿Se amplía la lista (con su límite) y dónde canjea el usuario el token en la app?
**[AUTOALOJADO]** (cómo se hace el reset de un usuario).

**Q-11 · Recuperación de contraseña sin admin.** Sin SMTP en v1. ¿Se confirma que la
recuperación es siempre vía admin (y break-glass para el Owner), con un texto en el login que lo
diga? **[SPOTIFY]** para el texto, **[AUTOALOJADO]** para el mecanismo.

**Q-12 · 2FA.** Fuera de v1 (UI-Q36). ¿La fila «Two-factor authentication · Off» se oculta o
se muestra deshabilitada? (regla de D-46: no ajustes sin función real → probablemente ocultar).

**Q-13 · Cambiar el propio email.** ADR-0006 §8 lo trata como crítico; no hay UI ni uso del
email (sin SMTP). ¿Existe el campo email en v1 y es editable? ¿Para qué sirve?

**Q-14 · Borrar mi propia cuenta.** No aparece en el prototipo ni hay permiso en el catálogo.
¿Un Listener puede borrarse a sí mismo? (el Owner no puede sin transferir). **[SPOTIFY]**.

**Q-15 · Tipos de journal de M24a.** D-105 obliga a fijar aquí el formato de
`user_disabled`, `user_reenabled`, `role_changed`, `owner_transferred`, `credential_changed`.
¿Y la desvinculación de Last.fm (ya existe desde M21 sin journal): se le añade escritor en
M24a o espera? El journal es append-only: un formato mal fijado es caro.

**Q-16 · Estado real de tombstone, espejo y `credential_state`.** Las especificaciones se
contradicen (D-104 frente a m5b §2.4, §6, §11.6). Hay que medir el esquema antes de
especificar. No es pregunta para el owner: es una verificación previa a la especificación.

**Q-17 · Propagación inmediata.** Al desactivar o cambiar de rol a un usuario conectado,
¿se emite `account.permissions_changed` y el cliente se rehace (ADR-0009), y existe ya la caché
de sesiones con `NOTIFY` que ADR-0006 §5 promete (<1 s)? Si no existe, la desactivación tarda
lo que tarde el access token en caducar (≤15 min). Afecta a lo que el owner verá al probar.

**Q-18 · Invitaciones de un usuario eliminado.** D-92 dice que se borran todas (creadas y la
propia) y que las terminales se retienen 30 días. ¿La lista de invitaciones muestra
terminales, o sólo pendientes?

**Q-19 · Transferencia de Owner: experiencia.** El antiguo Owner pasa a Admin y el nuevo pierde
sus sesiones. ¿Doble confirmación (escribir el nombre), reauth previa, y qué ve el nuevo Owner
al volver a entrar? **[AUTOALOJADO]**.

**Q-20 · Editar perfil y cabecera.** ¿Entran en M24a el nombre visible, el avatar («PNG or JPG,
up to 2 MB»), la bio y «Listener since… / N tracks»? D-327 no los nombra.

**Q-21 · Pantalla de auditoría.** `GET /admin/audit` existe sin pantalla. ¿M24a la añade (los
eventos administrativos nacen aquí) o se deja a M24b?

**Q-22 · Desactivar frente a eliminar en la UI.** ¿Se ofrecen las dos en el mismo sitio, con
qué textos y qué advertencia sobre lo que se conserva (audio de la pool, auditoría
seudonimizada)? **[AUTOALOJADO]**.

---

## 5. Riesgos

1. **Conflicto de alcance (Q-1)**: implementar «borrar historial» rompería D-169/D-171 ya
   aprobados y probados en M8.
2. **Cero diseño de escritorio y casi cero de acciones** (Q-2, Q-3): el milestone es sobre
   todo UI sin fuente visual; riesgo alto de rediseño tras la prueba del owner.
3. **Código de borrado con defecto conocido de privilegios** (Q-5): un arreglo apresurado
   devolviendo `DELETE`/`INSERT` a `melora_app` reabre el ataque I1 de m5b §12.
4. **Estado de tombstone/journal/`credential_state` sin verificar** (Q-16): especificar sobre
   documentos contradictorios es el patrón «mis datos son el primer sospechoso».
5. **Revocación diferida** (Q-17): si no hay caché con `NOTIFY`, un usuario desactivado sigue
   dentro hasta 15 min; el owner lo verá como fallo.
6. **Endpoint público no listado** (Q-10): `credential-reset/redeem` chocaría con la prueba de
   arquitectura de la lista cerrada.
