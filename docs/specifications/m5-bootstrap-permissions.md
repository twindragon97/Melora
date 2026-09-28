# M5 — Bootstrap, permisos y roles: especificación operativa

Fecha: 2026-09-28 · Estado: **ALCANCE CONFIRMADO** · §11 respondido por el owner el 2026-09-28

Formato de `docs/implementation-plan.md` §9, igual que `m2-handshake.md`,
`m3-login.md` y `m4-sessions.md`. Lo que aquí se decide se decide una vez: el
catálogo de permisos está **congelado** por contrato de API, así que un error de
nombre cuesta una mayor de API entera.

---

## 0. De dónde parte M5

M4 quedó aprobado el 2026-09-28. La sesión sobrevive al cierre de la app, rota
su credencial y se puede cerrar desde la lista de dispositivos. Lo que **no**
existe todavía es autorización: el servidor sabe **quién** eres y no sabe **qué
puedes hacer**.

El estado real, verificado en el árbol el 2026-09-28:

- `app_user` tiene `role`, pero **no** `permissions_version`, y no hay ninguna
  tabla de permisos.
- Ninguna ruta del servidor comprueba un permiso. Las cuatro rutas autenticadas
  de M4 solo exigen sesión.
- **En el cliente, todo usuario que inicia sesión hereda los permisos de Owner**
  de `mock_users.joel` (`session_controller.dart:525-529`, y lo mismo en
  `resume`). No es un descuido: es andamiaje de M0 que M3 y M4 dejaron
  deliberadamente en pie porque `permissions[]` llega en M5
  (`m3-login.md`:674, `m4-sessions.md`:126-128).

### 0.1 Las tres deudas que milestones anteriores dirigieron aquí

1. **`/me/bootstrap` es "la fuente correcta" de identidad** y M4 la difirió
   (`m4-sessions.md`:798-804). Mientras tanto el cliente persiste `id`,
   `username` y `display_name` junto al refresh token para poder pintar algo al
   arrancar.
2. **"La primera vez que el servidor diga *esto no puedes hacerlo* es M5"**
   (`m4-sessions.md`:132).
3. **Los permisos de demostración siguen vivos** (`m4-sessions.md`:843-844).

---

## 1. Qué es M5

Cuatro cosas, y ninguna es una pantalla nueva:

1. **Permisos reales, persistidos y resueltos en el servidor**, conforme al
   catálogo congelado de ADR-0006 §1.
2. **`GET /api/v1/me/bootstrap`**, la llamada que le dice al cliente quién es y
   qué puede hacer (ADR-0011 §5).
3. **Autorización de verdad en las rutas**: el permiso que una ruta declara pasa
   a ser el permiso que se comprueba.
4. **D-96 y D-97**, las dos decisiones que salieron de las pruebas del owner:
   una sola sesión por dispositivo, y recordar la dirección del servidor.

Y en el cliente: **retirar el andamiaje que inventa permisos** y consumir los
reales.

### 1.1 Qué **no** es M5, dicho explícitamente

- **No es administración de usuarios.** Crear, invitar, desactivar, eliminar y
  cambiar roles es **M24a**. M5 construye el mecanismo de autorización, no las
  pantallas que lo usan.
- **No es auditoría.** ADR-0006 §13.1 exige auditar los cambios de rol y de
  permisos; `audit_event` es **M5b**. Los cambios de M5 no se auditarán, y eso
  no se puede rellenar hacia atrás (§10).
- **No es reautenticación.** `POST /auth/reauth` (ADR-0006 §8) protege
  operaciones críticas que todavía no existen. Sigue siendo M5b.
- **No hay contenido real todavía.** El catálogo es M6.

---

## 2. Esquema: migración `0005`

### 2.1 `app_user.permissions_version`

Entero, `NOT NULL DEFAULT 1`. Se incrementa cuando cambian el rol o las
concesiones de ese usuario. ADR-0006 §1 regla 2 lo exige "para invalidar
cachés".

**No tiene consumidor en M5 y se emite igual.** No hay caché de sesiones en
proceso (limitación 1 de M4) ni canal de eventos (`account.permissions_changed`
es M19). Se introduce ahora porque añadirlo después obligaría a una migración
sobre una tabla ya viva y a un cambio del contrato de `/me/bootstrap` — y
añadirlo vacío hoy no cuesta nada.

### 2.2 `user_permission_grant`

ADR-0006 §1 regla 2: "las excepciones individuales se modelan como
concesiones/revocaciones por usuario **sobre el paquete del rol**".

| Columna | Tipo | Nota |
|---|---|---|
| `user_id` | uuid | `ON DELETE CASCADE` |
| `permission` | text | Un identificador del catálogo congelado |
| `granted` | boolean | `true` concede, `false` **retira** algo que el rol sí da |
| `created_at` | timestamptz | |

Clave primaria `(user_id, permission)`. Una fila por excepción, no una lista de
permisos efectivos: **los permisos efectivos no se persisten**, se resuelven
(§3). Persistirlos obligaría a reescribir cada fila al cambiar un paquete de
rol, y esa es exactamente la clase de duplicado que se desincroniza en silencio.

D-35 nombra el único caso que hoy existe de verdad: `downloads.request` es
"concedible y **retirable** individualmente".

**M5 no expone ningún endpoint para modificar concesiones.** La tabla existe y
se resuelve; quien la escriba es M24a. Se adelanta el esquema, no la interfaz.

### 2.3 `session.device_id` (D-96)

Texto, **anulable**. Ver §6.

### 2.4 Permisos de los roles de base de datos

`melora_app`: `SELECT` sobre `user_permission_grant`; nada de escritura mientras
no exista quien la escriba (M24a). `melora_worker`: **nada**, con prueba, como
en M4. `melora_owner`: la migración.

---

## 3. Resolución de permisos en el servidor

```
permisos_efectivos(usuario) =
      paquete_de_rol(usuario.role)
    ∪ { p : grant(usuario, p, granted = true) }
    \ { p : grant(usuario, p, granted = false) }
```

Tres reglas que esto hace cumplir, y que conviene decir por separado:

1. **La comprobación nunca compara cadenas de rol** (ADR-0006 §1). El rol solo
   elige un paquete.
2. **Los paquetes viven en el código, no en la base**, y son los tres de
   ADR-0006 §1: Listener, Admin, Owner. Meterlos en la base invitaría a
   editarlos en producción sin revisión, que es cómo se conceden privilegios
   sin que nadie lo note.
3. **Una revocación individual gana siempre al paquete.** El orden de la
   fórmula no es cosmético: si un permiso está concedido por el rol y retirado
   individualmente, queda retirado.

### 3.1 Las reglas duras de objetivo (`canActOn`)

ADR-0006 §2 define una función `canActOn(actor, target, action)` que se aplica
**antes** del permiso. En M5 **no hay ninguna operación con objetivo** —nadie
modifica a otro usuario hasta M24a—, así que:

> M5 **implementa y prueba** `canActOn` como función de dominio, sin llamador de
> producción. M24a la engancha.

Es exactamente lo que M4 hizo con `revoke_sessions_for_user`, y por el mismo
motivo: escribir la regla junto a su prueba mientras el modelo está fresco es
barato; reconstruirla dentro del milestone que además dibuja pantallas, no.

El cliente ya tiene estas reglas implementadas **en memoria**
(`admin_controller.dart:141-144`, `:228-238`, `:267-285`). Es el modelo correcto
en el lado equivocado. **M5 no lo retira** —no hay servidor que lo sustituya
hasta M24a— pero lo marca en el código como andamiaje con fecha de caducidad.

---

## 4. `GET /api/v1/me/bootstrap`

Autenticado. ADR-0011 §5 lo define como "lo que el cliente necesita para
dibujarse entero" en una sola llamada, y §9 lo declara el endpoint de
resincronización.

### 4.1 Lo que devuelve M5

```json
{
  "user": {
    "id": "…",
    "username": "joel",
    "display_name": "Joel",
    "email": "…",
    "role": "owner",
    "created_at": "2026-09-01T10:00:00Z"
  },
  "permissions": ["library.read", "playback.use", "…"],
  "permissions_version": 1,
  "server_features": []
}
```

**`created_at` viaja porque el dato existe.** No estaba en el diseño
original de este endpoint, y su ausencia obligaba al cliente a tomar la fecha
de alta del usuario de demostración: una cuenta recién creada veía en su propio
perfil el año de alta de otra. Un hueco es honesto; un dato de otra persona, no.
Añadirlo es aditivo y por tanto legal dentro de `/api/v1` (ADR-0011 §5).

**`role` viaja, y solo para pintar.** ADR-0006 §1 prohíbe *autorizar* por rol;
no prohíbe *mostrarlo*. La interfaz aprobada enseña la etiqueta del rol
(`admin_screen.dart:209-218`) y sin este campo no se puede pintar. Queda escrito
aquí para que ninguna revisión futura lo lea como una contradicción: **el
servidor nunca lee este campo para decidir nada**; es un dato de presentación,
igual que `display_name`.

### 4.2 Lo que **no** devuelve M5, y por qué no es un incumplimiento

ADR-0011 §5 enumera además `server_settings`, `personalization: { state }` y
`linked_accounts[]`. Los tres se **omiten** en M5:

| Campo | Por qué se omite |
|---|---|
| `server_settings` | Nadie ha enumerado nunca qué contiene. Inventarlo ahora es peor que dejarlo fuera |
| `personalization.state` | Lo fija ADR-0014, que no existe |
| `linked_accounts[]` | Last.fm es M21 |

Omitir hoy y añadir después es **aditivo**, y por tanto legal dentro de `/api/v1`
(ADR-0011 §5). Lo contrario —publicar un campo con forma inventada y corregirlo
luego— sería un cambio incompatible y costaría `/api/v2`.

**`server_features[]` sí viaja**, aunque hoy sea una lista vacía: es el
mecanismo de compatibilidad del §5 del ADR y la lista vacía significa "nada
opcional anunciado", no error.

### 4.3 Cuándo lo llama el cliente

Dos momentos, y ninguno más: **tras un login correcto** y **al reanudar la
sesión al arrancar**. No se llama en cada pantalla; el estado vive en
`SessionController`.

### 4.4 Qué pasa si falla — **la decisión que evita repetir el fallo de M4**

Hoy, ocho pantallas hacen esto (verificado sin truncar, 2026-09-28):

```dart
permissions.isEmpty ? rolePermissions[Role.listener]! : permissions
```

Es decir: **si no hay permisos, finge que el usuario es Listener.** Con
permisos de mentira nunca se nota. Con permisos reales, un `/me/bootstrap` que
falle produce una app que funciona, se ve bien y esconde la administración sin
decir por qué. Es la misma forma del fallo de M4: piezas correctas, mal
conectadas, y nada en rojo.

**Decisión: se retira el respaldo. Un bootstrap que falla es un error visible.**
El usuario queda autenticado pero la app muestra que no pudo cargar su perfil, y
ofrece reintentar. Nunca se adivina un conjunto de permisos. Ver **P3**.

---

## 5. Autorización en las rutas: el permiso declarado **es** el comprobado

### 5.1 El problema que se arregla ahora porque luego sería caro

Las rutas ya declaran una "capacidad" cada una, que es lo que hace pasar AT-4.
Hoy hay exactamente cuatro, verificado el 2026-09-28:

```
session.logout · session.list · session.revoke_one · session.revoke_scope
```

**Ninguna existe en el catálogo congelado**, y ADR-0006 §1 prohíbe
explícitamente una taxonomía paralela. Hoy no hace daño porque nadie autoriza
con ella. En cuanto los permisos sean reales habría dos vocabularios y una tabla
de traducción entre ellos, que es donde se cuelan los fallos de autorización.

**Decisión: la etiqueta declarada pasa a ser el permiso que se exige.** Con
cuatro rutas el cambio es de una tarde; dentro de dos milestones sería una
migración incómoda.

### 5.2 El valor que faltaba

Gestionar **tus propias** sesiones no es ninguno de los 25 permisos del
catálogo, y no debe serlo: cualquier usuario autenticado lo puede hacer. Para
eso se añade un valor explícito, que **no** es un permiso:

```python
requires_session_only()   # en vez de requires_capability("session.list")
```

Las cuatro rutas de M4 pasan a declararlo. Un valor explícito y no la ausencia
de declaración, porque la ausencia es indistinguible del olvido — que es lo que
AT-4 existe para cazar.

### 5.3 AT-7: el permiso declarado se comprueba de verdad

La revisión de código de M4 señaló que AT-6 comprueba la **presencia** de
`require_session` en el árbol de dependencias, no que el handler **use** la
sesión. Con permisos, la versión fuerte de ese problema es peor: una ruta puede
declarar `users.read` y no comprobarlo.

**AT-7, nueva:** toda ruta que declare un permiso debe tener en su árbol de
dependencias la comprobación de **ese mismo** permiso, comparando el
identificador, no la presencia de una función cualquiera.

Y como este proyecto lleva cinco comprobaciones de arquitectura que aprobaron
estando ciegas, AT-7 nace con sus casos negativos: una ruta que declara un
permiso y no lo comprueba, una que comprueba **otro** distinto del declarado, y
una que declara un identificador que no está en el catálogo.

### 5.4 La lista pública se recorta a lo que existe

`PUBLIC_ENDPOINTS` contiene hoy tres caminos que no existen: `/auth/register`,
`/invitations/preview` y el callback de Last.fm. Hallazgo de la revisión de M4.
Están exentos por adelantado, así que el día que alguien registre una ruta ahí,
la comprobación la dejará pasar sin sesión y sin que nadie lo decida.

**Se recortan a los cuatro que existen** y cada uno vuelve cuando se escriba su
endpoint. "Deniega por defecto" debería ser cierto, no una intención.

---

## 6. D-96 — Una sola sesión por dispositivo

Decidido por el owner el 2026-09-28, tras proponer la dirección MAC y aceptar la
alternativa. El razonamiento de por qué no la MAC está en
`docs/discovery/open-questions.md` D-96 y no se repite aquí.

### 6.1 Qué es el identificador

Un valor aleatorio de 128 bits que **genera la app** la primera vez que arranca
y guarda localmente. No se deriva de nada del aparato. No identifica al usuario.
No sirve fuera de Melora, y se tira reinstalando.

Viaja en `POST /api/v1/auth/login` como campo **opcional**, junto a
`device_name` y `platform`.

### 6.2 La clave es `(user_id, device_id)`, no `device_id`

Si la clave fuera solo el identificador, **dos usuarios en el mismo PC se
expulsarían mutuamente**. Con un servidor doméstico compartido en casa —que es
exactamente el caso de uso de Melora— eso sería un fallo grave de aislamiento
multiusuario, y de los que se descubren tarde.

Al entrar, el servidor revoca las sesiones vivas **de ese usuario** con ese
mismo `device_id`. Motivo nuevo en el conjunto cerrado de `revoke_reason`:
`superseded_by_same_device`.

### 6.3 Qué pasa sin identificador

Un cliente que no lo mande —uno antiguo, o uno que no pudo guardarlo— crea una
sesión con `device_id` nulo y **no revoca nada**. El campo es opcional por
obligación: ADR-0011 §5 prohíbe convertir un opcional en obligatorio dentro de
una mayor.

**Dónde se guarda: corregido al implementarlo (2026-09-28).** Esta
especificación decía que el identificador fuera a un almacenamiento normal,
separado del almacén seguro, porque no es una credencial. El razonamiento sigue
siendo cierto y aun así **la decisión era mala**, y conviene dejar por qué:

- Llevarla a cabo exigía **una dependencia nueva** (`shared_preferences` o
  `path_provider`) y **abrir la prueba de confinamiento** a un segundo fichero
  con permiso para escribir a disco — la misma comprobación que la revisión de
  M4 acababa de reforzar tras encontrarla vigilando el nombre del paquete en
  vez del invariante.
- El beneficio de ese precio solo aparece en **Linux sin `libsecret`**, que no
  es plataforma de v1 (D-07: Android y Windows).

Pagar una dependencia y un agujero en una comprobación de seguridad por una
plataforma que no soportamos es mal negocio. **El identificador y la dirección
del servidor (§7) comparten el almacén seguro**, con el motivo escrito en
`token_store.dart`. Queda como limitación (§10): el día que Linux sea
plataforma de verdad, esto se revisa junto con el punto 4 de ADR-0017.

### 6.4 Interacción con "Remember this device"

El mismo aparato que entra primero sin recordar y después recordando revoca su
sesión anterior. Es el comportamiento deseado —una fila por aparato— y se deja
escrito porque no es evidente.

---

## 7. D-97 — Recordar la dirección del servidor

Decidido por el owner el 2026-09-28.

La dirección del último servidor se persiste **siempre**, al margen de la
casilla, y la pantalla de conexión arranca con ella escrita. Hoy vive dentro de
`SessionResumeInfo`, que solo se guarda si se marcó "recordar"
(`session_controller.dart:541-549`), así que sin credencial se pierde también.

**Va al almacén seguro**, junto al identificador de aparato y por el mismo
motivo (§6.3): la alternativa costaba una dependencia nueva y un agujero en la
prueba de confinamiento, y solo compensaba en una plataforma que no es de v1.
No es un secreto y no se trata como tal; comparte guardián por no tener otro.

Consecuencias:

- `ADR-0017` punto 2 se matiza: lo que protege es que no se persistan
  **credenciales** de más, no que no se recuerde una URL.
- `resume()` deja de exigir `resumeInfo != null` para poder precargar la
  pantalla de conexión sin credencial.
- **`changeServer()` borra la dirección recordada.** Cambiar de servidor es
  decir explícitamente "ya no es ese".

---

## 8. El cliente: retirar lo inventado

### 8.1 El catálogo del cliente no es el del ADR

`lib/domain/user.dart:12-25` declara **12** permisos; el catálogo tiene **25** y
**ninguno se llama igual**. Se sustituye entero. Tres casos merecen atención:

| Hoy | Pasa a ser | Por qué importa |
|---|---|---|
| `downloadsManage` | `downloads.queue.read` **y** `downloads.queue.manage` | El cliente lo usa con los dos significados a la vez (`catalog_controller.dart:152-154` como "ver la cola", `profile_screen.dart:189` como "administra"). Al partirlo **cambia quién ve la tarjeta de administración** |
| `usersInvite` | `invitations.manage` | Renombrado por ADR-0006 §1.1 |
| `ownerOnly` | **desaparece** | No existe en el ADR. Verificado sin truncar el 2026-09-28: **ningún fichero de `lib/` lo consume**. Es un permiso muerto, no una función que se pierda |

### 8.2 `rolePermissions` se retira

`lib/domain/user.dart:29-60` decide en el cliente qué puede hacer cada rol. Es
literalmente lo que ADR-0006 §1 criterio 4 dice que **debe venir del servidor**.
Se retira, y con él los ocho respaldos del §4.4.

`enum Role` **se queda**: el rol se sigue mostrando, y ahora llega en
`/me/bootstrap`.

### 8.3 Dónde entran hoy los permisos, y dónde entrarán

Tres sitios (`session_controller.dart:525-529`, `:559-573`, `:876-888`) donde
hoy se copia `mock_users.joel` y se le cambian tres campos. Pasan a rellenarse
con la respuesta de `/me/bootstrap`.

Con eso desaparece el caso que hoy es más incómodo de explicar: **cualquier
usuario que iniciara sesión se convertía en Owner dentro de la app.** No era
explotable —el servidor no autoriza nada todavía— pero es el tipo de andamiaje
que deja de ser inofensivo en cuanto hay un segundo usuario.

### 8.4 El selector de rol del panel de demostración

Se retira **solo el selector de rol**: `overrideRole`
(`session_controller.dart:918-927`), `forcedRole` y `setForcedRole`
(`ui_flags_controller.dart:34`, `:76`), y la fila que los llama
(`settings_screen.dart:538-550`).

**El resto del panel `M0 demo states` se queda.** `m4-sessions.md`:843-844 lo
dice: los estados de Home, búsqueda, biblioteca, descargas y Last.fm los siguen
necesitando otros milestones. Retirar el panel entero rompería andamiaje que
todavía trabaja.

### 8.5 Las pantallas aprobadas no se rediseñan

| Pantalla | Qué cambia por dentro |
|---|---|
| Perfil móvil → tarjeta de administración (`profile_screen.dart:59, 86-89`) | La condición pasa a evaluarse con permisos reales |
| Ajustes escritorio → grupo de administración (`desktop_settings_screen.dart:113-116`) | Igual |
| Pantalla de administración (`admin_screen.dart:56-82`) | Sigue mostrando `RestrictedState` a quien no puede entrar, ahora de verdad |
| Cifras de instancia | Condicionadas a `server.settings.read` |
| Pantalla de conexión | Arranca con la última dirección escrita (§7) |

**La puerta "es administrador"** (`profile_screen.dart:186-189`) es hoy un `OR`
de tres permisos. ADR-0006 no define ninguna noción de "administrador", y su
criterio 3 prohíbe un permiso llamado como una pantalla. **Se queda como un `OR`
en el cliente**, actualizado al catálogo real: `users.read ||
server.settings.read || downloads.queue.read`. Es una decisión de presentación,
y el servidor la vuelve a comprobar en cada endpoint de todas formas.

---

## 9. Orden de trabajo

1. Respuestas del §11 y confirmación de alcance.
2. Migración `0005`: `permissions_version`, `user_permission_grant`,
   `session.device_id`, permisos de rol de base de datos.
3. Resolución de permisos y `canActOn` como dominio puro, con pruebas.
3b. **Comando de creación de usuario** (P1), alcance mínimo: crea la fila con
   Argon2id y rol, reutilizando la validación de contraseña de M3. Es lo que
   hace verificable el paso 9.
4. `GET /me/bootstrap`.
5. Autorización en rutas: `requires_session_only()`, el permiso declarado como
   comprobado, recorte de la lista pública, **AT-7 con sus casos negativos**.
6. D-96 en el servidor: `device_id` en el login y revocación por
   `(user_id, device_id)`.
7. Cliente: catálogo real, retirada de `rolePermissions` y de los ocho
   respaldos, consumo de `/me/bootstrap`, retirada del selector de rol.
8. D-96 y D-97 en el cliente.
9. **La prueba que de verdad demuestra M5**: en vivo, con un segundo usuario
   real de rol Listener, comprobar que la app **no** le muestra la
   administración y que el servidor le responde `403` si la pide igualmente.
   Sin esto, M5 repite el patrón de M4 (ver P1).
10. Revisión de código, auditoría de seguridad y paquete de pruebas del owner.

---

## 10. Limitaciones conocidas que M5 va a dejar

1. **Los cambios de permisos no se auditan.** ADR-0006 §13.1 los exige;
   `audit_event` es M5b y no se puede rellenar hacia atrás.
2. **`permissions_version` no tiene consumidor**: sin caché de sesiones y sin
   canal de eventos, cambiar los permisos de un usuario conectado no se refleja
   hasta que vuelva a arrancar la app.
3. **No hay forma de conceder o retirar un permiso individual**: la tabla existe
   y se resuelve, pero quien la escriba es M24a.
4. **`canActOn` queda sin llamador de producción** hasta M24a.
5. **Las cuatro secciones de `/admin/*` siguen vacías de contenido real**
   (M24a, M24b, M24c). M5 decide **quién llega** y qué ve quien no puede.
6. **En escritorio, `/admin` a secas renderiza la pantalla de ajustes**, no la
   de administración (`desktop_router.dart:212`), lo que contradice el
   comentario de `routes.dart:70`. Verificado el 2026-09-28. Probablemente sea
   correcto —en escritorio la administración vive dentro de Ajustes— y lo que
   está mal es el comentario, pero queda anotado en vez de corregido a ciegas.
7. **El prototipo tiene una sección `admLibrary`** (`ui-map.md:56`) que el
   cliente nunca implementó. No es de M5; queda como discrepancia de
   descubrimiento.
8. **"Invited" se pinta como si fuera un rol** (`ui-map.md:216`); en ADR-0006 es
   el estado de una invitación. Cosmético, se resuelve en M24a.
9. **Un `device_id` en un fichero normal se puede copiar.** Copiarlo no da
   acceso a nada: solo haría que dos instalaciones se consideren el mismo
   aparato y se expulsen mutuamente. Molesto, no peligroso.
10. **Sigue sin haber `POST /auth/reauth`** (M5b).

---

## 11. Preguntas para el owner — **respondidas el 2026-09-28**

### P1 — ¿Cómo creamos el segundo usuario? (bloqueante de método) · **Respuesta: A**

**El problema.** M5 es autorización, y con un solo usuario —tú, Owner, con todos
los permisos— **no hay forma de comprobar que funciona**. Un Listener que ve
menos es la única prueba real, y crear usuarios es M24a.

Esto es literalmente el patrón que produjo el fallo de M4: piezas correctas que
nadie podía ver mal conectadas.

| Opción | Qué cuesta |
|---|---|
| **A. Un comando de servidor** (`melora create-user`) *(recomendada)* | Pequeño, sin interfaz, sin contrato de API. Sirve además para recuperación y para pruebas de todos los milestones siguientes |
| B. Adelantar las invitaciones desde M24a | Trae endpoint, pantallas y modelo de invitación: es media M24a dentro de M5 |
| C. Insertar el usuario a mano en la base | No cuesta nada y no prueba nada: se salta el hasheo de contraseña y el camino real de alta |

**Recomiendo A.** Es la única que crea un usuario **por el mismo camino que el
producto**, sin arrastrar M24a.

> **Decisión del owner (2026-09-28): opción A.** Entra en M5 un comando de
> servidor para crear un usuario. Alcance mínimo y deliberado: crea la fila con
> su hash Argon2id y su rol, y nada más. No es administración de usuarios —no
> lista, no modifica, no borra—, porque eso es M24a.

### P2 — Cuando el mismo aparato vuelve a entrar y su sesión anterior muere, ¿se le dice? · **Decisión mía**

D-96 hace que entrar en el mismo dispositivo revoque la sesión anterior. Si esa
sesión estaba abierta en otra ventana, muere sin avisar.

**Recomiendo no decir nada**: es consecuencia directa de una acción del propio
usuario, en el mismo aparato, y un aviso de "hemos cerrado tu otra sesión"
asustaría más de lo que informa. Es coherente con P3 de M4.

> **Decidido así (2026-09-28).** No necesita criterio de producto: es la
> consecuencia visible de una acción del propio usuario en su propio aparato.

### P3 — ¿Qué ves si el servidor no puede decirle a la app quién eres? · **Respuesta: error visible**

Si `/me/bootstrap` falla tras un login correcto, hoy la app fingiría que eres un
Listener y escondería la administración sin explicar nada (§4.4).

**Recomiendo un error visible con botón de reintentar**, y no entrar a la app
hasta resolverlo. Es más incómodo y es honesto: la alternativa es que un fallo
de red te presente una versión recortada de tu propio servidor y te deje
pensando que algo se rompió.

> **Decisión del owner (2026-09-28): error visible con reintentar.** La app no
> entra hasta poder cargar el perfil. Se retiran los ocho respaldos del §4.4 sin
> sustituto silencioso.

### P4 — ¿Quieres ver tu rol en la app? · **Decisión mía**

Para pintar la etiqueta de rol, `/me/bootstrap` tiene que devolver `role`
(§4.1). Es un dato de presentación y el servidor nunca lo usa para autorizar.

**Recomiendo que sí**: la interfaz aprobada ya lo muestra, y quitarlo sería
rediseñar una pantalla aprobada por una razón que no existe.

> **Decidido así (2026-09-28).** `role` viaja en `/me/bootstrap` como dato de
> presentación. El servidor no lo lee jamás para autorizar (§4.1).
