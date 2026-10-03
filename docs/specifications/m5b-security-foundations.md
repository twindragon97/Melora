# M5b — Bases de seguridad: auditoría, tombstones, journal y seudonimización

Fecha: 2026-09-30 · Estado: **ALCANCE CONFIRMADO** · §9 respondido por el owner
el 2026-09-30 (D-101, D-102, D-103)

Formato de `docs/implementation-plan.md` §9.

M5b no añade ni una pantalla. Es el milestone que hace que, a partir de él,
**quede rastro de lo que pasa** — y la mitad de lo que construye no se puede
rellenar hacia atrás.

---

## 0. De dónde parte M5b

M6 quedó aprobado el 2026-09-30. Estado verificado en el árbol:

- **No existe ninguna tabla de auditoría, tombstone ni journal.** Las
  migraciones llegan a `0006` (catálogo).
- **`session.reauth_at` sí existe** desde la migración `0002`, y **nadie la
  escribe**: `POST /auth/reauth` (ADR-0006 §8) no está implementado. La columna
  se adelantó en M3 y lleva desde entonces esperando a su endpoint.
- No hay ningún `security_sequence`, ni estado `CREDENTIAL_RESET_REQUIRED`, ni
  derivación de `k_tombstone` desde la clave maestra.

### 0.1 Lo que milestones anteriores dirigieron aquí

| Deuda | De dónde viene |
|---|---|
| El Owner creado en el bootstrap **no tiene entrada de auditoría**, y una instancia que actualice a M5b nunca la tendrá | `m3-login.md`:79-82, 454 |
| `security.refresh_reuse_detected` — la revocación de una familia por reutilización — hoy solo es un log | `m4-sessions.md`:91, 460 |
| Los cambios de permisos **no se auditan**, y "eso no se puede rellenar hacia atrás" | `m5-bootstrap-permissions.md`:65, `m4-sessions.md`:904 |
| `POST /auth/reauth` protege operaciones críticas "que todavía no existen" | `m5-bootstrap-permissions.md`:68 |
| El *break-glass* del Owner, **pendiente de confirmación** y bloqueante de cerrar M5b | ADR-0006 §"Reconciliación", `implementation-plan.md`:403 |

### 0.2 Lo que ya está decidido y M5b no vuelve a decidir

Este milestone llega con **más contrato escrito que ninguno hasta ahora**.
ADR-0006 §13 especifica la auditoría campo por campo, el tombstone, la
operación de seudonimización y sus tres propiedades garantizadas, la retención
y los disparadores de integridad. Nada de eso se rediscute.

| Qué | Dónde |
|---|---|
| Qué se audita, la estructura de `audit_event` y las cinco reglas de contenido | ADR-0006 §13.1 |
| `user_tombstone`: campos, unicidad, y que el vínculo solo se recorre en un sentido y con la clave | ADR-0006 §13.2 |
| `pseudonymize_audit`: pasos, orden en la transacción, y por qué las FK son `RESTRICT` | ADR-0006 §13.3 |
| Retención propia, `retention_days_at_insert` y por qué acortar no acorta lo ya escrito | ADR-0006 §13.5 |
| Append-only, el disparador que rechaza cualquier `UPDATE` que no sea el de §13.3, y el modelo de amenaza (frente a la API, no frente al operador del host) | ADR-0006 §13.6 |
| Emisión atómica al journal: misma transacción que el cambio | ADR-0006, D-88 |
| `CREDENTIAL_RESET_REQUIRED` y por qué avisar no basta | D-88 |
| Los tres flujos de recuperación sin email | D-88 a D-94 |
| Categoría `InstanceState`: la auditoría **no** se borra con el usuario | D-85 |

---

## 1. Qué es M5b

1. **`audit_event`**: la tabla, el escritor, la retención, los disparadores de
   integridad y `GET /api/v1/admin/audit` con `audit.read`.
2. **`user_tombstone` y `pseudonymize_audit`**: el vínculo de un solo sentido
   entre una cuenta eliminada y su seudónimo.
3. **`POST /auth/reauth`** y la comprobación de frescura de 5 minutos.
4. **El *break-glass* del Owner** (D-101): procedimiento de operador en el host,
   de un solo uso, con confirmación explícita y auditado.

**Fuera, por D-104 y D-105:** el diario de seguridad y el estado
`CREDENTIAL_RESET_REQUIRED`. Ninguno de los dos tiene un escritor en M5b -- el
primero nace en M24a con la primera operación que lo escribe, el segundo en M25
con la reconciliación que lo activa.

### 1.1 Qué **no** es M5b, y por qué (propuesta, §9 P2)

- **No es la reconciliación tras restaurar.** Su único disparador es una
  restauración, y la restauración es **M25**. Lo que M5b sí hace es **dejar
  escrito el journal** desde ahora, que es la parte que no se puede rellenar.
- **No son las pantallas de administración.** Crear usuarios, eliminarlos,
  cambiar roles y generar tokens de reset son **M24a**. M5b construye el rastro
  y el mecanismo; M24a construye quien los usa.
- **No es el backup.** M25.

---

## 2. Esquema: migración `0007`

### 2.1 `audit_event`

Los campos exactos de ADR-0006 §13.1, con `retention_days_at_insert` de §13.5.
Las claves ajenas a `app_user` son **`ON DELETE RESTRICT`** a propósito: si la
seudonimización no se hubiera ejecutado, el borrado del usuario **falla**, en
vez de dejar referencias colgantes o —mucho peor— borrar auditoría en cascada.

Restricción de fila de §13.1 regla 5: `actor_user_id` y `actor_pseudonym` no
pueden ser ambos no nulos; ídem para el objetivo.

### 2.2 `user_tombstone`

`subject_digest` = `HMAC-SHA256(k_tombstone, user_id)`, **único**. `pseudonym`
= `deleted-user:<128 bits de CSPRNG en base32 Crockford>`, **único**. Sin
`user_id` en claro, sin nombre, sin email, sin rol.

### 2.3 El diario — **corregido el 2026-09-30, antes de implementarlo**

Escribí aquí una tabla `security_journal_entry` con un `security_sequence`.
**Las dos cosas estaban mal**, y conviene que quede el rastro:

- **El nombre no es ése.** ADR-0004 §8.2 lo llama `tombstone_journal_entry`.
  Inventar un tercer vocabulario para algo ya nombrado es exactamente lo que
  acabo de corregir en ADR-0006 §10.
- **Y sobre todo, el medio no es una tabla.** La copia **autoritativa** del
  diario es un fichero JSON Lines en
  `/data/instance/security-journal/journal.jsonl`, en un volumen que ninguna
  restauración sobrescribe. Eso es justo lo que lo hace servir: un diario que
  viviera solo en PostgreSQL **volvería atrás con el volcado** y no podría
  saber que un usuario se eliminó después del backup (ADR-0004 §8.2, el
  ejemplo de los días 1, 5 y 10). Lo que sí hay en la base es un **espejo
  transaccional**: `user_tombstone`, `tombstone_journal_entry(generation PK,
  tombstone_id, journaled_at)` y un contador `deletion_generation` en una fila
  única de instancia.

El orden lo decide `generation`, un entero monótono de instancia que **no
retrocede con una restauración**, nunca `deleted_at`: los relojes mienten.

### 2.3.1 Y una contradicción entre ADR que hay que resolver (§9 P4)

**D-88 dice que el diario cubre siete tipos de evento** —eliminación,
desactivación, reactivación, cambio de rol, transferencia de Owner, cambio de
credencial y desvinculación de cuentas externas—. **ADR-0004 §8.2 define tres**
(`journal_initialized`, `user_deleted`, `tombstones_overridden`) y dice
literalmente que los tipos adicionales **"no están decididos"**.

Y hay un hecho que decide la urgencia: **hoy no puede ocurrir ninguno de los
siete**. No existe eliminar usuario, ni desactivar, ni cambiar rol, ni
transferir Owner, ni cambiar contraseña, ni Last.fm. Todas esas operaciones
son M24a o posteriores. El diario que M5b escribiera no tendría **ni un solo
escritor**.

### 2.4 `app_user.credential_state`

`active` | `credential_reset_required`. El login por contraseña se bloquea en
el segundo, con su propio `code` de `problem+json` distinguible de credenciales
incorrectas y de cuenta desactivada.

### 2.5 Disparadores de integridad (§13.6)

Un disparador rechaza todo `UPDATE` sobre `audit_event` que no sea exactamente
la transición de §13.3, **incluida la inversa** (devolver identidad a una fila
ya seudonimizada), y todo `DELETE` de una entrada no caducada. El rol de
aplicación no puede desactivar disparadores.

**Y aquí hay que decir con precisión de qué protege.** El modelo de amenaza de
§13.6 es **frente a la API y frente a la aplicación**, no frente a quien
administra la máquina: quien tiene superusuario de PostgreSQL puede hacer lo
que quiera. Escribirlo importa porque un disparador da sensación de
inviolabilidad que no tiene, y esa sensación es exactamente el tipo de
afirmación de más que este proyecto lleva persiguiendo.

---

## 3. La auditoría empieza a escribirse: qué queda registrado desde M5b

Con lo que existe hoy, los escritores reales son pocos y conviene nombrarlos,
porque la diferencia entre "hay auditoría" y "hay auditoría de algo" es justo
lo que se comprueba:

| Evento | De dónde sale | Existe hoy |
|---|---|---|
| `security.refresh_reuse_detected` | M4, revocación de familia | **Sí**, hoy solo es un log |
| `auth.session.revoked` (por el propio usuario, por aparato, por alcance) | M4 | **Sí** |
| `users.create` | bootstrap del Owner (M3) y `melora create-user` (M5) | **Sí** |
| `audit.retention.purged` | el propio mantenimiento de M5b | nace aquí |
| `settings.audit_retention.changed` | el ajuste de §13.5 | nace aquí |
| Cambios de rol, permisos, invitaciones, credenciales de proveedor | **M24a y M24b** | no |

**El Owner ya creado no tendrá su entrada** (`m3-login.md`:82). ADR-0006 deja a
M5b decidir si se escribe una entrada `system` de "auditoría iniciada". La
propuesta es **sí**: una entrada `audit.started` con actor `system` que diga
desde cuándo hay rastro. Sin ella, un diario que empieza en blanco es
indistinguible de uno al que le han borrado el principio.

---

## 4. `POST /auth/reauth`

Contraseña de la sesión actual → actualiza `session.reauth_at`. Una operación
crítica exige `now() - reauth_at <= 5 min`, comprobado en el servidor y **por
petición** (ADR-0006 §8).

En M5b **una sola operación crítica existe de verdad**: cambiar
`audit.retention_days`. Las demás (transferir Owner, eliminar usuario, conceder
Admin, credenciales de proveedor, borrar medios) llegan con M24a y M24b.

Se implementa igualmente, y con la misma disciplina que M6 aplicó a
`available_actions[]`: la comprobación de frescura se escribe entera y se prueba
entera, aunque hoy la use un solo llamador. Una guarda de reautenticación
estrenada con prisa el día que haya cinco operaciones críticas es peor que una
estrenada con una.

---

## 5. `GET /api/v1/admin/audit`

Solo lectura, paginada por cursor opaco (ADR-0011 §3), filtrable por acción,
recurso, intervalo y actor —usuario existente **o seudónimo**—. Exige
`audit.read`, que tienen Admin y Owner.

**No existe ninguna operación que resuelva un seudónimo a un usuario**, y no la
habrá: es la propiedad que hace que la seudonimización sirva de algo.

Es la primera ruta del proyecto que declara un permiso real del catálogo
congelado. Hasta ahora todas eran `session-only`, así que **AT-7 nunca ha
comprobado su caso positivo contra una ruta de producción**: existe, tiene sus
casos negativos, y nunca ha visto una ruta que declare un permiso y lo exija de
verdad. M5b es donde eso deja de ser teórico.

---

## 6. Orden de trabajo

1. Derivación de `k_tombstone` desde la clave maestra (ADR-0006 §10).
2. Migración `0007`: las cuatro tablas/columnas, las FK `RESTRICT`, los
   disparadores y los `GRANT`.
3. `audit/`: el escritor, las reglas de contenido de §13.1, la retención.
4. `pseudonymize_audit` y el tombstone, con sus tres propiedades probadas.
5. El journal y `security_sequence`, con emisión atómica.
6. Conectar los escritores que ya existen (M3, M4, M5).
7. `POST /auth/reauth` y la frescura de 5 minutos.
8. `GET /api/v1/admin/audit`.
9. `CREDENTIAL_RESET_REQUIRED` en el login.
10. Revisión de código, auditoría de seguridad, Owner Test Package.

---

## 7. Cómo se prueba un milestone sin pantallas

`implementation-plan.md` §5 lo dice para los milestones técnicos: **operativo o
de seguridad — arrancar, inspeccionar, provocar fallos, verificar garantías**, y
**no se inventa una integración Flutter artificial**.

La parte del owner será, en esencia: provocar un evento de seguridad real
(reutilizar un refresh token), comprobar que queda registrado, comprobar que
**no** puede borrarlo ni editarlo, y comprobar que acortar la retención no
borra lo ya escrito. Nada de eso necesita interfaz.

---

## 8. Limitaciones que M5b va a dejar

1. **El Owner original no tiene entrada de creación** y no se puede rellenar.
2. **La reconciliación tras restaurar no existe** (si se acepta §9 P2): el
   journal se escribe y nadie lo reaplica todavía.
3. **Los tres flujos de recuperación no tienen interfaz**: M24a.
4. **Casi nada escribe auditoría todavía**, porque casi ninguna operación
   administrativa existe (§3).
5. **El disparador no protege frente al superusuario de la base** (§2.5).
6. **`audit.retention_days` no tiene pantalla**: se cambia por API o por CLI.

---

## 9. Preguntas para el owner — **respondidas el 2026-09-30**

Las tres se registran en `docs/discovery/open-questions.md` como **D-101**,
**D-102** y **D-103**. El owner aceptó las tres recomendaciones.

### P1 — El *break-glass* del Owner · **Respuesta: A (D-101)**

ADR-0006 lo diseñó y lo dejó **"pendiente de confirmación del owner"**, y
`implementation-plan.md` dice que **bloquea cerrar M5b**. Es el procedimiento
para cuando el Owner pierde el acceso y no hay nadie por encima que pueda
autorizarle un reset.

El diseño, tal cual está escrito: lo ejecuta **el operador en el host**, con
acceso al servidor y al keyring; **nunca se expone por la API**; es de **un
solo uso**; exige **confirmación explícita**; y queda **auditado** con actor
`system` y marca `break_glass`.

- **A (recomendada): confirmarlo tal cual y construirlo en M5b.** Hoy tu única
  salida documentada si pierdes la contraseña es la de M3: borrar la fila del
  Owner y reiniciar, que lo recrea desde el `.env`. Funciona, pero **no deja
  rastro de nada** y depende de que el `.env` siga teniendo la contraseña.
  El break-glass la sustituye por algo explícito, de un solo uso y auditado.
- **B: confirmarlo y construirlo en M25**, que es donde aparece el caso que lo
  hace imprescindible (tras una restauración, el único Owner bloqueado). Cerrar
  M5b con esto pendiente contradice el plan, así que habría que anotarlo como
  desviación consciente.

Recomiendo **A**: es una tarde de trabajo, y la alternativa que tienes hoy es
un borrado a mano sin rastro.

### P2 — ¿M5b construye también la reconciliación tras restaurar? · **Respuesta: A (D-102)**

El plan dice que `Delete User` no puede existir antes de "auditoría, tombstone,
Security Reconciliation Journal, seudonimización **y reconciliación**".

Mi lectura es que esa frase mezcla dos cosas con urgencias distintas:

- **Escribir** el journal no puede esperar: lo que no se registre entre hoy y
  M25 no se puede rellenar.
- **Reaplicarlo** solo ocurre al restaurar un backup, y el backup es M25.

- **A (recomendada): M5b escribe el journal; M25 lo reaplica.** La lógica de
  reconciliación es de lo más intrincado del proyecto —determinista,
  idempotente, con invariante de un solo Owner— y construirla ahora significa
  escribirla **sin ninguna forma de ejercitarla de punta a punta**, porque no
  hay restauración que la dispare. M6 acaba de enseñarme lo que cuesta el
  código sin quien lo ejercite.
- **B: construirla entera ahora**, lectura literal del plan. Queda escrita y
  probada con dobles, y M25 la estrena.

Recomiendo **A**, y lo digo sabiendo que es una lectura más estrecha que la
frase del plan.

### P3 — Los valores de retención de la auditoría · **Respuesta: A (D-103)**

ADR-0006 §13.5 propone **730 días** por defecto y un **mínimo duro de 180**, y
los deja "pendientes de calibración". Es tu instancia y es tu rastro.

- **A (recomendada): 730 / 180 tal cual.** Dos años de historial en un servidor
  doméstico no es nada de espacio, y el mínimo duro impide que un administrador
  futuro acorte la retención para tapar algo reciente.
- **B: otros valores.** Dime cuáles.

Recuerda que, decidas lo que decidas, **acortar la retención nunca acorta la
vida de lo ya escrito** (§13.5): esa es la regla que impide usar el ajuste como
borrador.

---

## 10. Gate de M5b

Los siete pasos de siempre, más lo que el plan añade: el *break-glass*
resuelto (§9 P1) y la revisión de seguridad obligatoria, que en este milestone
no es un trámite — es el milestone entero.

---

## 11. Decisiones tomadas al implementar la auditoría (2026-10-02)

Cinco preguntas que la implementación levantó y que no estaban resueltas en
ADR-0006 §13. Se deciden aquí para que nadie las vuelva a tropezar.

### 11.1 `audit.started` no caduca — **desviación consciente de §13.5**

§13.5 dice que la purga borra las entradas vencidas, sin excepciones, y
`audit.started` vence a los 730 días como cualquier otra. **Se la exime.**

El motivo es que, si la purga se la llevara, la siguiente entrada escribiría
una `audit.started` nueva y el diario afirmaría haber empezado en una fecha
falsa. La entrada existe precisamente para que un diario que empieza en blanco
se distinga de uno al que le han borrado el principio; purgarla la convierte en
lo contrario de lo que es. Es la letra de §13.5 contra su propósito, y manda el
propósito.

### 11.2 La purga es una transacción por ejecución, no por lote

Confirmar por lotes dejaría filas borradas sin su resumen si el proceso muere
a mitad. El resumen es lo que hace que un borrado tenga rastro, así que o se
confirman juntos o no se confirma nada.

**Coste asumido:** con un número enorme de filas vencidas, una transacción
larga. Hoy es irrelevante —la retención es de dos años y la instancia tiene
unas pocas entradas— y el día que deje de serlo, el arreglo es acotar la
ejecución, no soltar el resumen.

### 11.3 `display_name` sí guarda el nombre de usuario, y no contradice la regla 1

La regla 1 de §13.1 dice que **nunca** se guarda el username. Y §13.1 define a
la vez columnas de instantánea (`actor_display_name`, `target_display_name`).
En Melora el `display_name` por defecto **es** el username, así que acaba ahí.

No es una contradicción: la regla 1 habla del **contenido** —`change_summary` y
`reason`—, que es donde un dato personal quedaría escondido en un campo que la
seudonimización no sabe mirar. Las columnas de identidad son justo las que
`pseudonymize_audit` pone a `null` (§13.3), así que están contempladas y tienen
salida. Lo que la regla prohíbe es el username **fuera** de ellas.

### 11.4 Qué revocación de sesión se audita

Se auditan `DELETE /me/sessions/{id}` y `POST /me/sessions/revoke`, y **solo
cuando algo se revocó de verdad** — una revocación que no encontró nada que
revocar no es un hecho que registrar.

**`/auth/logout` no se audita.** Cerrar la propia sesión es la acción más
corriente de la aplicación y llenaría el diario de ruido sin añadir nada:
§13.1 pide auditar acciones **sensibles**, y M5b §3 enumera la revocación por
aparato y por alcance, no el logout ordinario.

### 11.5 El actor de `users.create` es `system`

Tanto el bootstrap del Owner como `melora create-user` ocurren **sin nadie
autenticado**: no hay actor usuario que registrar, y inventarlo sería peor que
no tenerlo. Se distinguen con `{"origin": "bootstrap"|"console"}` en el
resumen.

### 11.6 Lo que sigue sin escritor, dicho para que no parezca olvido

`settings.audit_retention.changed` y el resto de eventos administrativos no
tienen quien los escriba porque **las operaciones no existen** (M24a y M24b).
`pseudonymize_audit` y el tombstone son los pasos 4 y 5 de §6, todavía
pendientes.

## 12. Lo que se encontró atacando las guardas (migración `0009`)

La auditoría de seguridad de M5b devolvió **BLOCK** con un motivo que era
correcto: nadie había **ejecutado** nunca un ataque contra los disparadores
append-only. Estaban leídos y razonados, y todas las pruebas que los cubrían
usaban el rol que la implementación había decidido usar, no el rol de un
atacante. La auditoría intentó hacerlo y Windows le negó los puertos para
levantar un PostgreSQL de usar y tirar.

`scripts/attack_audit_triggers.py` ejecuta los diez ataques contra `melora_ci`
con los roles reales. Ocho garantías se cumplían. Dos no:

| # | Lo que se pudo hacer de verdad | Cerrado por |
|---|---|---|
| I1 | `melora_app` se fabrica un `user_tombstone` con un digest cualquiera y aplica su seudónimo a las filas de un usuario **vivo**: la fila se queda, el recuento no cambia, la atribución desaparece. Y como el disparador obliga a poner `reason` a `NULL` al mover el bloque de objetivo, el único efecto garantizado del ataque es destruir evidencia. | `0009` le quita `UPDATE` sobre `audit_event` e `INSERT` sobre `user_tombstone` |
| D1 | `DELETE FROM audit_event WHERE action = 'audit.started'` en una instancia más vieja que su retención. La exención de §11.1 estaba **solo dentro de la purga**: la protección era "la purga es educada", no "la base lo impide". La siguiente entrada habría escrito una `audit.started` nueva y el diario afirmaría haber empezado en una fecha falsa. | la condición pasa al disparador de borrado |

Un tercero, sin explotación demostrada, se corrigió igual porque era gratis:
`audit_event_stamp_on_insert()` era la única función de estas migraciones sin
`SET search_path`, y resolvía `pg_class` sin calificar para decidir si quien
escribe es el propietario.

### 12.1 Lo que esto le deja pendiente a M24a

ADR-0004 §8.4 pone la reconciliación tras restaurar en manos de `melora_app`, y
va a necesitar seudonimizar. **No se resuelve devolviéndole el privilegio**: la
forma correcta es una función `SECURITY DEFINER`, el patrón que ya usan
`audit_retention_days()` y la purga de `0008`.
`tests/integration/test_user_deletion.py::test_the_application_role_cannot_pseudonymize_at_all`
está ahí para que ese milestone no reabra el boquete sin darse cuenta; se
comprobó que falla de verdad al devolver el privilegio, no solo que pasa sin él.

### 12.2 La lección, que ya es la tercera vez

Una prueba que usa el rol de la implementación no prueba nada sobre un
atacante, y una guarda no cuenta hasta que se ha ejecutado contra el fallo que
dice atrapar. Los dos agujeros estaban cubiertos por pruebas verdes.

## 13. Los dos gates de M5b, y lo que encontraron (2026-10-02)

Ambos devolvieron **APPROVE WITH FINDINGS** tras cerrarse los agujeros de §12.
Once hallazgos; ninguno era un bypass de autenticación o autorización
alcanzable desde la red.

| # | Hallazgo | Estado |
|---|---|---|
| SEC-F1 | La guarda del último Owner filtraba por `status = 'active'`, así que un Owner `disabled` no era el último Owner de nadie y `delete-user` lo borraba dejando la instancia con **cero**. Es el mismo error que `bootstrap.py` ya había corregido en M3 (`_owner_id`), repetido en otro módulo. | Cerrado |
| SEC-F2 / CR-F3 | **Los dos gates, por separado.** El ancla del break-glass la sella PostgreSQL; el testigo (`session.created_at`) lo escribía el proceso api. El predicado comparaba dos relojes, y un desfase ordinario rompía D-106 por los dos lados: api atrasado, el consumo no se veía nunca y el tope de 24 h **no se activaba jamás**; api adelantado, una sesión anterior al reset contaba como consumo y dejaba al Owner fuera un día entero. | Cerrado: `created_at` lo sella la base |
| SEC-F4 | El fallo cerrado de D-91 cubría la clave que **falta**, no la que es **otra**. Restaurar un backup con cualquier base64 de 32 bytes arrancaba en silencio, y con la clave equivocada la seudonimización acuña seudónimos **nuevos** para las mismas personas. | Cerrado: migración `0010` y `data/keyring_check.py` |
| SEC-F5 | La comprobación del fichero de clave miraba los bits de permiso pero no el dueño: un `0600` de **otro** usuario pasaba. | Cerrado |
| CR-F1 | `StatementError.__str__` pega `[SQL: ...] [parameters: ...]`, y ni `delete_user` ni `create_user` traducían `SQLAlchemyError`. Un fallo de base imprimía `user_id`, `display_name`, correo y, en el alta, el **hash de la contraseña** -- mientras `cli.py` promete en su docstring que nunca imprime el identificador de la cuenta. | Cerrado: `hide_parameters=True` en los motores **y** traducción en las dos operaciones |
| CR-F2 | AT-9 miraba dos módulos; `identity/bootstrap.py` era ya un tercero. Sus seis variables eran invisibles, y de las seis compose pasaba tres: `MELORA_OWNER_*_FILE` -- la vía que usa un despliegue con secretos de Docker, documentada en ADR-0006 §7 -- no llegaba al contenedor. **Exactamente la clase de fallo por la que AT-9 existe.** | Cerrado: AT-9 ampliada y compose pasa las seis |
| CR-F4 | El log del bootstrap decía "Ya existe un Owner **activo**" en un camino que también se toma con uno desactivado, y el consejo del break-glass mandaba a un arranque que en ese caso no crea nada. Es la instrucción que alguien seguirá sin acceso a la instancia. | Cerrado (solo mensajes) |
| CR-F5 | El comentario que justifica escribir la entrada antes del `UPDATE` razonaba solo el caso de *acortar* la retención. | Cerrado (comentario) |
| CR-F6 | Errata: "un un veredicto". | Cerrado |
| SEC-F3 | El ancla del break-glass filtra por `target_user_id`, que la seudonimización anula. Hoy es inalcanzable (la guarda de SEC-F1 más el índice de Owner único, y un Owner nuevo tiene otro id). | **Anotado para M24a**, no cerrado: la transferencia de propiedad podría hacerlo alcanzable |
| CR-F4b | La guarda de `_owner_id` **sí** cubre Owners no activos: el gate lo comprobó y no hay hueco ahí. | Sin acción |

### 13.1 Y uno que no encontró ningún gate

`scripts/verify_keyring_posix.py` llamaba a `load_keyring` con
`key_versions_in_use=frozenset(...)`, un parámetro que dejó de existir cuando se
convirtió en `read_versions_in_use=callable`. O sea: **el script fallaba en cada
llamada** y no comprobaba nada desde entonces. No lo vio nadie porque es un
script y ninguna prueba lo llama; apareció al ir a añadirle la comprobación de
SEC-F5. Está arreglado, y las ocho comprobaciones pasan en el contenedor.

La lección es la de siempre con una vuelta de tuerca: una comprobación que vive
fuera de la batería no tiene quien la mantenga, así que se queda atrás en
silencio. Lo mismo vale para `scripts/attack_audit_triggers.py`.

### 13.2 Lo que ningún gate llegó a revisar

Los dos lo dijeron explícitamente, y es la deuda que M5b deja:

1. **Los ~6.000 líneas de tests nuevos.** La revisión solo leyó las tres pruebas
   de arquitectura. Nadie ha comprobado si alguna aprueba estando ciega, ni si
   alguna usa el rol de la implementación al afirmar algo sobre un atacante.
   Dado el historial de este proyecto, es la pregunta abierta más importante.
2. Las migraciones `0007` y `0008` por dentro.
3. Las superficies HTTP, confirmadas **leyendo** y no ejecutando.
4. Dependencias, contenedor y despliegue.

## 14. Las pruebas, auditadas buscando cuáles aprueban ciegas (2026-10-03)

Los dos gates dijeron que esto era la deuda más importante que dejaba M5b, y
tenían razón: **había pruebas ciegas, escritas por mí**. Esta es la décima vez
que aparece el patrón en el proyecto.

### 14.1 Corregidas

| # | Prueba | Por qué aprobaba sin comprobar nada |
|---|---|---|
| 1 | `test_audit_schema.py::test_retencion_inicial_es_730_dias` | El fixture `_reset` escribe `_DEFAULT_RETENTION_DAYS` **antes** de cada prueba, y ésta leía ese valor y lo comparaba con la misma constante: `730 == 730` después de haber escrito 730. Con una migración que sembrara 365 pasaba igual. Su propio docstring lo confesaba sin darse cuenta: *"`_reset` la deja en el valor inicial, que es el que fija la migración"* -- daba por supuesto justo lo que había que comprobar. Ahora el valor sale **de la migración** (se importa) y se compara con el número de D-103 escrito a mano |
| 3 | `test_audit_purge.py::test_the_purge_function_does_not_bypass_the_delete_trigger` | La fila tenía un día, así que el `WHERE` de la función ya la excluía y **el disparador no se ejecutaba nunca**. Pasaba con `audit_event_guard_delete` borrado. Renombrada a lo que sí comprueba, y retirada la afirmación falsa del docstring |
| 6 | `test_audit_writers.py::test_every_role_that_writes_gets_the_timestamp_and_retention_from_the_database` | Afirmaba `== 730`, que es también el valor por defecto del ajuste: pasaba con una constante en el código o con el disparador borrado (desde `0008` las columnas tienen `DEFAULT`). Ahora el ajuste se mueve a un valor insólito, y el fixture lo devuelve |
| — | `test_user_deletion.py` (fallo de auditoría simulado) | `pytest.raises(RuntimeError)` sin `match=`: cualquier `RuntimeError` de cualquier sitio lo satisfacía |
| — | `test_admin_audit_route.py`, dos pruebas de privacidad | Afirmaban una página **vacía**. Habrían pasado igual si el escenario no hubiera escrito nada. Añadido un control positivo a cada una |

### 14.2 Pendientes, con su razón

Confirmadas leyendo, no corregidas todavía:

- **Hallazgo 2** (`test_audit_writers.py:355`): afirma que el log no lleva el nombre de usuario, pero el fallo se inyecta con un `INSERT` que no lo contiene. Pasaría aunque se registrara `str(exc)`. Exige rehacer el inyector para que falle el `INSERT` real.
- **Hallazgo 5**: dos purgas "concurrentes" dan el mismo resultado en serie y sin `SKIP LOCKED`; no se comprueba que hubiera solapamiento.
- **Hallazgo 8**: del disparador de seudonimización solo se ataca el bloque del **actor**. Quitar la condición equivalente del bloque de **objetivo** no lo detecta ninguna prueba.
- **Hallazgo 9**: las revocaciones de `0009` no tienen una prueba por privilegio. `test_user_deletion.py` ataca como aplicación pero falla en el primero que encuentra, así que regresar **uno** de los dos `REVOKE` seguiría pasando. Los cubre `scripts/attack_audit_triggers.py`, que sí los separa.
- **Hallazgo 10** (`test_worker_runs_the_purge.py`): el docstring dice que comprueba el rol del motor y que se cierra; no comprueba ninguna de las dos.
- Menores: un `pytest.raises(DBAPIError)` genérico, un comentario falso sobre el orden CHECK/disparador, y un `monkeypatch.undo()` que deshace también el `MELORA_DB_NAME` del fixture (hoy inocuo).

### 14.3 Cada corrección, verificada rompiendo lo que dice proteger

Se aplicó la norma del proyecto: una comprobación no cuenta hasta que se ha
**ejecutado contra el fallo que dice atrapar**. Para cada una se restauró el
fallo, se vio fallar la prueba, y se volvió a arreglar.

| Corrección | Mutación aplicada | Resultado |
|---|---|---|
| Retención inicial (hallazgo 1) | `_DEFAULT_RETENTION_DAYS` de la migración `0007` a 365 | **Falla.** Antes pasaba: leía lo que su propio fixture había escrito |
| Retención del ajuste (hallazgo 6) | `audit_retention_days()` reescrita en `melora_ci` para devolver la constante 730, y restaurada desde el fuente de la migración | **Fallan los tres casos** (app, worker, owner). Antes pasaban, porque 730 era también el valor esperado |
| `match=` en el fallo de auditoría | El `RuntimeError` inyectado pasa a tener otro mensaje | **Falla.** Antes cualquier `RuntimeError` lo satisfacía |
| Control positivo, seudónimo inexistente | El escenario deja de escribir entradas | **Falla** |
| Control positivo, filtro por `user_id` borrado | Primero el escenario sin entradas (**pasó**: `delete_user` escribe su propia entrada, así que el diario no quedaba vacío y la precondición no se violaba); luego `TRUNCATE audit_event` justo antes de las aserciones | **Falla.** El control está vivo |

La fila de abajo merece una nota, porque es la lección en pequeño: la primera
mutación **no** hizo fallar la prueba, y la conclusión fácil habría sido "el
control no sirve". Lo que pasaba es que la mutación no violaba la precondición
que el control vigila. Hizo falta una segunda mutación para demostrarlo. Una
mutación que no rompe nada no prueba que la comprobación esté ciega, igual que
una prueba verde no prueba que el código esté bien.

El hallazgo 3 no lleva mutación porque la corrección fue **retirar una
afirmación falsa** del nombre y del docstring, no añadir cobertura.

Estado al cerrar: `951 passed, 3 skipped`, los diez ataques de
`scripts/attack_audit_triggers.py` bloqueados y las ocho comprobaciones POSIX
del llavero en verde dentro del contenedor.

Los seis hallazgos de §14.2 siguen pendientes.
