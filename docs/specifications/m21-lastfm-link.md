# M21 · Vincular la cuenta de Last.fm

Fecha: 2026-10-29. Origen: **D-287, D-288**. Entradas (hechos con `fichero:línea`, no se repiten aquí):
ADR-0033 (diseño técnico, migración 0044; estado Propuesta), `docs/discovery/m21-lastfm-link-inventory.md` §1-§2,
`docs/research/lastfm-link-2026-10.md`, ADR-0012 (enmendada por ADR-0033), ADR-0011 §6.

Marcas: **[DM-n]** decisión del arquitecto en esta spec; **[a verificar en la pieza X]** dato no leído al escribirla
que la pieza comprueba al empezar (no es una decisión abierta: si el dato contradice la spec, la pieza para y avisa).

## 0. Decidido y lo que esta spec añade

Del owner (D-288, literal, no se reabre): espera **en la misma tarjeta** con «Ya he autorizado» / «Abrir otra vez» /
«Cancelar», y paso solo a «Vinculado como <usuario>» (.1); ventajas atenuadas «Coming soon», «Recently scrobbled»
oculto (.2); vuelta por SSE, **sin deep link** (.3); sin clave en el servidor ⇒ botón desactivado con explicación, y a
Owner/Admin dónde configurarla (.4); `url_launcher` (.5); **una cuenta de Last.fm por servidor** (.6); desvincular con
confirmación y el texto de D-66 (.7); «Powered by Last.fm» con enlace (.8).

Del ADR-0033 (no se redecide): credenciales por entorno (las dos o ninguna); AES-256-GCM con `cryptography`, formato
`0x01‖nonce‖ct+tag`, AAD `melora.field.v1|<tabla>|<columna>|<id>|<key_version>`; tablas `lastfm_link` y
`lastfm_link_pending`; callback público con página neutra; `MELORA_PUBLIC_URL`; sondeo en el worker 1/30 s;
`account.link_changed`; `read_versions_in_use` ampliado.

Decisiones de esta spec:
- **[DM-1] Un único recurso de estado, discriminado por `state` (cadena), con todas las claves siempre presentes**
  (`null` cuando no aplican). El cliente **nunca** elige variante por presencia de clave. Un `state` desconocido ⇒
  el cliente lo trata como `unknown` (tarjeta de error con «Try again» que relee), no lanza. Claves desconocidas se
  ignoran. Motivo: un campo nuevo ya rompió una vez el cliente instalado porque su parser discriminaba por clave.
- **[DM-2] Atender un pendiente = bloqueo de fila en dos pasos, no reinserción.** Quien atiende un pendiente (botón,
  callback o sondeo):
  1. `SELECT` simple: ¿hay pendiente **vivo** (`outcome IS NULL AND expires_at > now()`)? Si no ⇒ botón `404
     lastfm_no_pending`; callback, página neutra; sondeo, nada.
  2. `SELECT … FOR UPDATE SKIP LOCKED` de esa fila. Vacío ⇒ otro la está atendiendo: el botón responde `200` con
     `state = pending` **sin llamar a Last.fm** (el SSE llegará); callback y sondeo no hacen nada.
  3. Con la fila bloqueada, `auth.getSession` con *timeout* 10 s dentro de la transacción: éxito ⇒ inserta
     `lastfm_link` y borra el pendiente en la **misma** transacción; 14 ⇒ actualiza `next_poll_at` y confirma; otro
     error terminal ⇒ DM-3; `unavailable` ⇒ confirma sin cambios (reintentable).
  Invariante: **una sola `getSession` con éxito por token** y nunca dos llamadas simultáneas sobre el mismo token.
  La transacción queda acotada por el *timeout* de `httpx`.
- **[DM-3] El motivo de un fallo sobrevive a la relectura.** Sin esto, un fallo detectado por callback o sondeo
  (caducado, cuenta ya usada aquí) se perdería: el SSE no lleva datos y la relectura diría `not_linked`. La fila de
  `lastfm_link_pending` **no se borra** en fallo terminal: queda con `outcome` (`expired` |
  `already_linked_elsewhere` | `rejected` | `provider_error`), `finished_at`, y token y hash a `NULL`. Se borra al
  iniciar otra vinculación, al pulsar «Cancel»/«OK» (§1.4) o a las 24 h. **Enmienda menor a ADR-0033 §3.2** (dos
  columnas nuevas y `token_*` nulables con `CHECK` de coherencia): el orquestador la incorpora al aceptar el ADR.
- **[DM-4] Prefijo privado `/api/v1/me/integrations/lastfm`**; el callback se queda donde lo fija ADR-0011 §6.
- **[DM-5] Lo de Owner/Admin va en el mismo recurso** (`instance.missing_settings`), relleno sólo si el llamante
  puede administrar el servidor [a verificar en S5 el nombre del permiso], `null` para el resto. El handshake
  público no lo lleva nunca.
- **[DM-6] Se retira el panel de demo «Force Last.fm state»** (inventario #34) y su fuente `mock_lastfm`; no se deja
  tras *flag*. Motivo: con servidor real, forzar «Connected as» sin vínculo es mostrar un estado que no existe (lo
  que D-66 prohíbe), y los estados de la tarjeta ya se prueban con dobles en las pruebas de widget. Si el panel
  comparte fichero con otros forzados de demo, sólo se retira la sección de Last.fm [a verificar en C1].
- **[DM-7] Textos en inglés** (idioma de la app), propuestos en §4.2; revisables por el owner en la aceptación. Los
  de D-66 conservan su sentido literal.
- **[DM-8] Topes propios** (configurables, en `platform/config.py`): iniciar 6/min por usuario; confirmar 12/min por
  usuario; callback 20/min por IP (ADR-0011 §6).
- **[DM-9] `auth_error` se puede reemplazar sin desvincular:** `POST /link` está permitido con vínculo en
  `auth_error` (al tener éxito, la fila nueva sustituye a la antigua); `409 lastfm_already_linked` sólo con
  `linked`. En M21 `auth_error` no se produce (lo pone el error 9 en M22), pero el contrato y la tarjeta lo cubren.

## 1. Contrato HTTP

Todas bajo sesión salvo el callback; errores en el formato `problem` existente con `code`. **Ninguna** respuesta,
cabecera ni error lleva `sk`, token de Last.fm, `shared_secret` ni `api_sig`. `api_key` sólo aparece dentro de
`authorize_url`.

### 1.1 `GET /api/v1/me/integrations/lastfm` — estado

```json
{
  "state": "not_configured | not_linked | pending | linked | auth_error",
  "username": "string | null",
  "linked_at": "RFC3339 | null",
  "pending": {
    "authorize_url": "https://www.last.fm/api/auth/?api_key=…&token=…[&cb=…]",
    "expires_at": "RFC3339",
    "callback_available": true
  },
  "last_failure": "expired | already_linked_elsewhere | rejected | provider_error | null",
  "instance": {
    "state": "configured | not_configured",
    "missing_settings": ["MELORA_LASTFM_API_KEY", "MELORA_LASTFM_SHARED_SECRET", "MELORA_PUBLIC_URL"]
  },
  "manage_apps_url": "https://www.last.fm/settings/applications"
}
```

(`pending` y `missing_settings` pueden ser `null`; la clave está siempre.)

Reglas:
- `not_configured` cuando la instancia no tiene credenciales; gana sobre todo lo demás salvo `linked` /
  `auth_error` (un vínculo existente se muestra aunque luego se quiten las variables; desvincular sigue
  funcionando).
- `pending` sólo con pendiente **vivo**. Un pendiente caducado que el worker aún no ha cerrado se lee como
  `not_linked` con `last_failure = "expired"`.
- `username`/`linked_at` sólo con `linked`/`auth_error`; `pending` sólo con `pending`; `last_failure` sólo con
  `not_linked`.
- `missing_settings` lista **nombres** de variables, nunca valores; `MELORA_PUBLIC_URL` aparece aunque las
  credenciales estén (sin ella funciona sin callback, §2.7). `null` para quien no administra.
- `manage_apps_url` es fija (D-66) [a verificar en S4 la URL vigente de *Settings → Applications*].

### 1.2 `POST /api/v1/me/integrations/lastfm/link` — iniciar

Sin cuerpo. Llama a `auth.getToken`, sustituye cualquier pendiente o fallo anterior del usuario y devuelve `201` con
el **estado completo** de §1.1 (`state = pending`). Errores:

| HTTP | `code` | cuándo |
|---|---|---|
| 409 | `lastfm_not_configured` | sin credenciales |
| 409 | `lastfm_already_linked` | vínculo en `linked` (con `auth_error` se permite, DM-9) |
| 502 | `lastfm_unavailable` | red, 5xx, HTTPS/TLS fallido (fallo cerrado, D-63), códigos 11/16/29 |
| 502 | `lastfm_instance_rejected` | clave de instancia inválida o suspendida (10/26) [códigos a verificar en S4] |
| 429 | `rate_limited` | DM-8 |

### 1.3 `POST /api/v1/me/integrations/lastfm/link/confirm` — «Ya he autorizado»

Sin cuerpo. Aplica DM-2 al pendiente del usuario. Respuestas:
- `200` + estado `linked`: vinculado.
- `200` + estado `pending`: Last.fm respondió 14 (aún no autorizado) **o** otro proceso está atendiendo la fila. El
  cliente muestra «Not authorized yet» porque `state` sigue en `pending`; si era el segundo caso, el SSE corrige en
  segundos.
- `200` + estado `not_linked` con `last_failure`: fallo terminal (DM-3).
- `404 lastfm_no_pending`: sin pendiente vivo.
- `502 lastfm_unavailable`: el pendiente se conserva; reintentable.
- `429 rate_limited`: DM-8.

### 1.4 `DELETE /api/v1/me/integrations/lastfm/link/pending` — cancelar / descartar fallo

Borra la fila pendiente (viva o con `outcome`). `204`, idempotente. El token emitido queda inutilizable para Melora
(su hash ya no existe); en Last.fm caduca solo.

### 1.5 `DELETE /api/v1/me/integrations/lastfm/link` — desvincular (D-66)

Borra `lastfm_link` (y con ella la `sk`) y cualquier pendiente. `204`, idempotente (también sin vínculo). No llama a
Last.fm (su API no tiene revocación). Audita y emite `unlinked` (§2.5, §2.8).

### 1.6 `GET /api/v1/integrations/lastfm/callback?token=…` — público

ADR-0033 §4: siempre `200 text/html` con la misma página estática neutra y cabeceras `Cache-Control: no-store`,
`Referrer-Policy: no-referrer`, CSP `default-src 'none'; style-src 'unsafe-inline'`. Busca por `token_hash` y, si hay
fila viva, aplica DM-2. Token ausente, malformado (fuera de `[A-Za-z0-9]{1,64}` [forma a verificar en S4]),
desconocido, caducado o usado ⇒ la misma página. Texto: «Melora — You can close this tab and go back to Melora.»
Sin nombre de usuario. 20/min por IP con el limitador existente [a verificar en S6 cuál y si es por proceso].

### 1.7 Anuncio de capacidades (`server_features[]` del handshake)

`lastfm.link` si hay credenciales; `lastfm.callback` si además hay `MELORA_PUBLIC_URL` [nombres exactos a verificar
en S5 contra `routes/server.py:53`]. Que el cliente instalado ignora capacidades desconocidas [a verificar en C2].
La tarjeta **no** depende del handshake: su verdad es §1.1.

### 1.8 Tiempo real

`account.link_changed {provider: "lastfm", state}` con `state` ∈ `linked | unlinked | pending | failed |
auth_error`; sin `username` ni ids de Last.fm. Sólo a las sesiones del dueño. El cliente instalado descarta tipos
desconocidos (precedente M20, `realtime_events.dart:209-210`). Al recibirlo, o al recibir `hello` (reconexión), el
cliente relee §1.1. El `state` del evento es sólo una pista; la verdad es la relectura.

## 2. Servidor

### 2.1 Cifrado de campos (pieza S1, primer uso del proyecto)

Tal cual ADR-0033 §2. Módulo `platform/field_encryption.py`: `encrypt_field(keyring, purpose, field_ref, plaintext)
-> (ciphertext: bytes, key_version: int)` y `decrypt_field(keyring, purpose, field_ref, ciphertext, key_version) ->
bytes`, con `field_ref = (tabla, columna, id_fila)` como valor inmutable. Excepción propia `FieldDecryptionError`
sin bytes ni texto en claro en su mensaje ni en `repr`. Dependencia `cryptography` con rango `>=N,<N+1` y
comentario de motivo [versión a fijar en S1 con `uv add`]. Las imágenes `api` y `worker` la llevan.

### 2.2 Configuración (pieza S2)

`MELORA_LASTFM_API_KEY`, `MELORA_LASTFM_SHARED_SECRET` (las dos o ninguna; secreto con `discard_env_variable`,
objeto `repr=False`), `MELORA_PUBLIC_URL` (absoluta `http(s)`, sin *query* ni fragmento, normalizada sin `/` final;
`http://` ⇒ aviso en el log). Un único cargador devuelve `LastFmCredentials | None` (el punto que cambiará M24b).
Leídas en `api` y `worker` [a verificar en S2 que el worker usa el mismo cargador de ajustes]. S2 también deja
dicho en su informe la **ruta del fichero de entorno** del despliegue, que necesita §7.

### 2.3 Migración 0044 (pieza S3)

ADR-0033 §3 + DM-3: en `lastfm_link_pending`, `token_hash`, `token_ciphertext`, `token_key_version` nulables;
`outcome text NULL` con tupla literal `_LASTFM_PENDING_OUTCOMES` y `CHECK`; `finished_at timestamptz NULL`;
`CHECK ((outcome IS NULL) = (token_hash IS NOT NULL AND token_ciphertext IS NOT NULL AND token_key_version IS NOT
NULL))`. `lastfm_link.lastfm_username_key = lower(name)` [a verificar en S4 que Last.fm no distingue mayúsculas en
los nombres; si los distingue, la clave es el nombre tal cual]. Índice parcial sobre `next_poll_at WHERE outcome IS
NULL`.

En la misma pieza, los puntos de contacto del ADR §3.3: `TRUNCATE` de `test_owner_bootstrap.py`,
`USER_SCOPED_TABLES`, `read_versions_in_use` que une `DISTINCT key_version` de tombstones + `lastfm_link` +
`lastfm_link_pending` (en `api_entrypoint.py` **y** `cli.py`; [a verificar en S3 el camino del worker]), y el
registro de borrado de usuario (D-24) que nombra la purga de ambas tablas (el CASCADE la hace). **Batería de
integración completa.**

### 2.4 Cliente de Last.fm (pieza S4)

`providers/lastfm_client.py` (único módulo con hosts de Last.fm; prueba de arquitectura): `get_token()`,
`get_session(token) -> (sk, name)`; firma `api_sig` = MD5 de los parámetros ordenados y concatenados + secreto
(oficial); `format=json`; sólo `https://ws.audioscrobbler.com/2.0/`; *timeout* 10 s; sin seguir redirecciones a otro
host. Construye `authorize_url = https://www.last.fm/api/auth/?api_key=…&token=…` y añade `cb` (URL-codificado)
sólo con `MELORA_PUBLIC_URL`. Taxonomía cerrada de errores: `not_yet_authorized` (14), `token_invalid` (4/15),
`instance_rejected` (10/26), `unavailable` (11/16/29/red/5xx/TLS) [códigos a verificar contra `/api/errorcodes` y
research §1]. Recibe un `httpx.Client` inyectado (dobles con `MockTransport` en pruebas). **Nunca** registra
parámetros ni cuerpos; las excepciones llevan el código de Last.fm, no la URL.

### 2.5 Servicio y rutas (pieza S5)

`LastFmLinkService` con iniciar / confirmar / cancelar / desvincular / leer estado sobre §1.1-§1.5, DM-2, DM-3 y
DM-9. Conflicto D-288.6: la violación del UNIQUE ⇒ `outcome = already_linked_elsewhere`; la `sk` se descarta sin
guardarse y no se dice a qué usuario. `rejected` = 4/15 en `getSession`. Auditoría (D-105): `lastfm.linked`,
`lastfm.unlinked`, `lastfm.link_failed` con el usuario de Melora y el motivo; **sin** nombre de usuario de Last.fm,
token ni `sk` [nombres de acción a verificar en S5 contra `audit/entry.py:19`].

### 2.6 Callback (pieza S6)

§1.6. Restaurar la entrada en `PUBLIC_ENDPOINTS` y el hueco de `session_enforcement.py:33`. **El *access log* no
escribe la *query string* de esta ruta** [a verificar en S6 si lo registra uvicorn, el middleware propio o ambos];
prueba de regresión que captura los registros de los dos y busca el token.

### 2.7 Sondeo y purga en el worker (pieza S7)

Un turno cada 5 s: toma hasta 10 pendientes vivos con `next_poll_at <= now()` y aplica DM-2 (paso 2 vacío ⇒ se
salta); tras un 14, `next_poll_at = now() + 30 s`. Pendientes con `expires_at <= now()` y `outcome IS NULL` ⇒
`outcome = expired`, `finished_at = now()`. Purga de filas con `finished_at < now() - 24 h`. `unavailable` no es
terminal (se reintenta al siguiente turno, hasta `expires_at`); `instance_rejected` sí (`provider_error`). Ése es
todo el presupuesto de D-67 que entra en M21. [a verificar en S7 cómo programa el worker sus bucles periódicos y
reutilizar el patrón.]

### 2.8 Evento (pieza S8)

Constante `ACCOUNT_LINK_CHANGED` junto a `PLAYLIST_IMPORT_CHANGED` en `realtime/hub.py`. Lo emiten iniciar
(`pending`), confirmar/callback/sondeo (`linked` o `failed`), cancelar y desvincular (`unlinked`). **Riesgo de
tamaño:** el sondeo corre en el worker y el hub vive en `api`; el runner de M20 corría dentro de `api`, así que puede
no existir aún un camino worker ⇒ hub [a verificar en S8 al empezar: si existe un `NOTIFY` que `api` escucha,
reutilizarlo; si no, S8 se parte en «canal worker ⇒ api» y «emisión», y se avisa antes de implementar]. Entrega sólo
a las sesiones del dueño [mecanismo a verificar en S8].

### 2.9 Privacidad y seguridad

- **Riesgo aceptado, en una frase para el owner:** *otro usuario de tu mismo servidor podría mandarte su enlace de
  vinculación y, si lo abres y autorizas, tu cuenta de Last.fm quedaría unida a su usuario de Melora; Last.fm te
  enseña el nombre de la app antes de autorizar y puedes revocarla en sus ajustes.* (ADR-0033 §3.2.)
- Nada de Last.fm en registros: ni `sk`, ni token, ni `api_sig`, ni `shared_secret`, ni el nombre de usuario de
  Last.fm (sólo el hecho y el usuario de Melora). Los fallos de descifrado registran tabla/columna/id/versión.
- El token nunca en el *access log* (§2.6). `authorize_url` sólo viaja en la respuesta autenticada al dueño.
- Todas las rutas son `me`: no hay forma de consultar el vínculo de otro usuario.

## 3. Migración 0044

Ver §2.3. Las migraciones anteriores son inmutables.

## 4. Cliente

### 4.1 Modelo y repositorio (C1-C2)

`LastFmLinkState` pasa a `{notConfigured, notLinked, pending, linked, authError, unknown}` (`linking` se renombra a
`pending`; `error` se sustituye por `authError` + `lastFailure`). `LastFmStatus` gana `username`, `pending
{authorizeUrl, expiresAt, callbackAvailable}`, `lastFailure`, `instance {state, missingSettings}`, `manageAppsUrl`.
Parser: `switch` sobre `state`; desconocido ⇒ `unknown`. Repositorio con las 5 llamadas de §1. Se retira el panel de
demo (DM-6) y `mock_lastfm.dart` deja de ser fuente; `recentlyScrobbled` desaparece de la pantalla (D-288.2).

### 4.2 La tarjeta — **componentes existentes** de `lastfm_screen.dart`

| Estado | Título / subtítulo | Acciones |
|---|---|---|
| `notConfigured` | «Last.fm isn't set up on this server» / usuario: «Ask your server admin to add a Last.fm API key.»; admin: «Set <missingSettings> on the server, then restart it.» | «Connect» desactivado |
| `notLinked` | título y subtítulo del prototipo | «Connect» |
| `notLinked` + `lastFailure` | aviso persistente en la tarjeta: `expired` «The link expired. Try again.»; `already_linked_elsewhere` «That Last.fm account is already linked to another user on this server.»; `rejected` «Last.fm didn't authorize Melora.»; `provider_error` «Last.fm couldn't be reached.» | «Connect» (inicia de nuevo), «OK» (§1.4) |
| `pending` | «Waiting for you to authorize Melora on Last.fm…», indicador de espera **distinto** de pausa/fallo, y la hora de caducidad | «I've authorized» (§1.3), «Open again» (reabre la misma `authorizeUrl`), «Cancel» (§1.4) |
| `linked` | «Connected as <username>» / «Your Last.fm account is linked.» (no «Melora sends every play…», que es M22) | «Disconnect» |
| `authError` | «Last.fm access was revoked or expired» | «Reconnect» (§1.2, DM-9), «Disconnect» |
| `unknown` | «Couldn't load your Last.fm status» | «Try again» |

- Las tres ventajas del prototipo («Automatic scrobbling», «Recommendations on Home», «Your loved tracks in sync»,
  con el texto de D-44 en lugar de «Mixes made for you») atenuadas con etiqueta «Coming soon» (D-288.2).
- Pie: «Powered by Last.fm» enlazando a `https://www.last.fm` (D-288.8, D-65; sin logo).
- «Connect»: §1.2 ⇒ el cliente comprueba que `authorizeUrl` empieza por `https://www.last.fm/api/auth` y la abre con
  `url_launcher` `LaunchMode.externalApplication`; si no abre, aviso persistente con «Copy link».
- «I've authorized» con respuesta `pending`: mensaje en sitio «Not authorized yet on Last.fm.», sin salir de la
  espera.
- Desvincular: hoja de confirmación existente con D-66: título «Disconnect Last.fm from Melora?», cuerpo «Melora will
  delete its copy of your Last.fm access. To revoke Melora's access on Last.fm too, manage your apps there.»,
  acciones «Disconnect» y «Cancel»; tras desvincular, aviso con «Manage apps on Last.fm» (`manageAppsUrl`).
  **Nunca** «Access revoked».
- `ui-feedback-guide.md` §3: cada botón responde en ≤ 100 ms en el propio control (estado ocupado, sin doble
  pulsación); errores con marca persistente; cambios anunciados (*live region*) y no sólo por color; animaciones
  paradas con `disableAnimations` **y** `reduceMotion`.

### 4.3 Móvil y escritorio

Misma pantalla y ruta en ambas (`Ajustes → Cuentas vinculadas → Last.fm`, D-20; rutas ya existentes, inventario
#3-#4). La entrada de Perfil (móvil) «Connected / Not connected» y la fila de Ajustes (escritorio) reflejan el
estado real; `pending` cuenta como «Not connected». El aviso de Home (#17) sigue el estado real.

### 4.4 Refresco (D-15)

`account.link_changed` o `hello` ⇒ relee §1.1 e invalida los dependientes ya cableados en `lastfm_controller.dart`
(Perfil, Ajustes, Home). El logout ya invalida (#33). Al volver la app a primer plano con `pending`, relee (cubre un
SSE caído mientras el navegador estaba delante).

## 5. Pruebas

**Sin red en ninguna**: Last.fm con `httpx.MockTransport` (servidor) y repositorio falso (cliente). La red real sólo
en §7. Cada prueba exige verla en rojo con su mutación, **pegar la salida, revertir** y comprobar `git diff` limpio
de `src`/`lib`.

| Id | Lado | Qué | Mutación |
|---|---|---|---|
| U-E | servidor unit | ida y vuelta; falla al cambiar cada componente del AAD (tabla, columna, id, versión), un byte del ct, el byte de formato; dos cifrados del mismo texto difieren; `repr`/mensaje de error sin texto en claro | AAD sin el id de fila |
| U-K | servidor unit | una sola variable ⇒ `ConfigurationError`; ninguna ⇒ `None`; secreto fuera del entorno y fuera de `repr`; `MELORA_PUBLIC_URL` inválida rechazada, `http` avisa | aceptar sólo una |
| U-L | servidor unit | `api_sig` con vector conocido; URL con/sin `cb`; mapeo 14/4/15/10/26/11/16/29/TLS; nada de token/secreto/`sk` en `caplog` ni en excepciones | 14 como terminal |
| A-L | arquitectura | sólo `providers/lastfm_client.py` contiene `audioscrobbler`/`last.fm` (salvo las URLs públicas fijas de §1.1, nombradas); tuplas literales de 0044 | host en otro módulo |
| U-S | servidor unit | transiciones de §1.1, prioridad de `not_configured`, `missing_settings` sólo para admin, DM-9 | mostrar `missing_settings` a todos |
| T1 | integración | `read_versions_in_use` ve versiones de las dos tablas; borrar usuario purga ambas; cifrado real contra la base | quitar una tabla de la unión |
| T2 | integración | iniciar sustituye; confirmar con 14 deja `pending`; dos confirmaciones concurrentes ⇒ una sola `getSession` y la otra `200 pending` sin llamar (DM-2 paso 2); sin pendiente ⇒ `404`; conflicto D-288.6 sin guardar `sk` ni revelar el otro usuario; desvincular idempotente y auditado sin identidad de Last.fm | quitar `SKIP LOCKED` |
| T3 | integración | callback: misma página, código y cabeceras en los 5 casos; consume el token una vez; *access log* sin token; la 21.ª petición por IP se limita | registrar la *query* |
| T4 | integración | sondeo: 14 reprograma a +30 s; éxito vincula y emite `linked`; caducado ⇒ `expired` + `failed`; purga a 24 h; evento sólo al dueño | `next_poll_at` sin sumar |
| U-C1 | cliente unit | parser: cada `state`, desconocido ⇒ `unknown`, claves extra ignoradas, `null`s | discriminar por presencia de `username` |
| W-C | cliente widget | tarjeta en los 7 estados, móvil y escritorio; «Connect» desactivado sin clave; URL ajena no se abre; confirmación D-66 sin «Access revoked»; ocupado ≤ 100 ms; sin animaciones con `reduceMotion` | abrir sin comprobar el host |
| U-C2 | cliente unit | `account.link_changed` y `hello` releen; Perfil/Home cambian sin reiniciar | no releer en `hello` |

## 6. Piezas (una por encargo; implementación + unitarias juntas, integración aparte)

| Pieza | Agente | Qué | Depende |
|---|---|---|---|
| S1 | `server-engineer` | `cryptography` + `field_encryption.py` + U-E | — |
| S2 | `server-engineer` | configuración §2.2 + U-K | — |
| S3 | `server-engineer` | migración 0044 + modelos/tuplas + puntos de contacto §2.3 · **batería de integración completa** | S1 |
| T-a | `test-verifier` | T1 | S3 |
| S4 | `server-engineer` | `lastfm_client.py` §2.4 + U-L + A-L | S2 |
| S5 | `server-engineer` | servicio + rutas §1.1-§1.5, §1.7, auditoría + U-S | S3, S4 |
| T-b | `test-verifier` | T2 | S5 |
| S6 | `server-engineer` | callback §1.6/§2.6 | S5 |
| S7 | `server-engineer` | sondeo y purga §2.7 | S5 |
| S8 | `server-engineer` | evento §2.8 en los cinco emisores (puede partirse, ver §2.8) | S6, S7 |
| T-c | `test-verifier` | T3 + T4 | S8 |
| C1 | `flutter-client-engineer` | retirar panel de demo (DM-6) + modelo y parser §4.1 + U-C1 | contrato fijado aquí (solapable) |
| C2 | `flutter-client-engineer` | repositorio + controlador real + `url_launcher` | C1 |
| C3 | `flutter-client-engineer` | tarjeta §4.2-§4.3 + W-C | C2 |
| C4 | `flutter-client-engineer` | refresco §4.4 + U-C2 | C3 |
| R / A | `code-reviewer` / `security-auditor` | diff completo antes del paquete; re-cierre de lo que se arregle después | todo |

Servidor en serie; cliente en serie y solapable con servidor (`model-policy.md` regla 7). Antes del paquete:
reconstruir `api` + `worker`.

## 7. Aceptación del owner (móvil y escritorio; red real sólo aquí)

**Paso previo (una vez):**
1. Con tu cuenta de Last.fm, crear la aplicación en `https://www.last.fm/api/account/create` (nombre «Melora»; el
   campo *Callback URL* puede quedar vacío: el `cb` va en cada petición). Apuntar *API key* y *Shared secret*.
2. Añadirlas al fichero de entorno del despliegue [ruta exacta: la da S2; el orquestador la rellena en el paquete].
   En PowerShell, sin que el secreto quede en el historial de la consola:
   ```powershell
   $envFile = "<ruta>\.env"
   $secret = Read-Host "Last.fm shared secret" -AsSecureString
   $plain = [System.Net.NetworkCredential]::new("", $secret).Password
   Add-Content $envFile "MELORA_LASTFM_API_KEY=<tu api key>"
   Add-Content $envFile "MELORA_LASTFM_SHARED_SECRET=$plain"
   Add-Content $envFile "MELORA_PUBLIC_URL=http://<IP-del-PC-en-la-LAN>:<puerto>"
   Remove-Variable plain, secret
   docker compose up -d --build api worker
   ```
   `MELORA_PUBLIC_URL` es la dirección con la que el **navegador del móvil o del PC** llega al servidor.

**Escenarios (en móvil y en escritorio):**
1. Sin las variables (antes del paso previo o quitándolas): la tarjeta dice que no está configurado y «Connect» está
   desactivado; tú como Owner ves qué variables faltan; un usuario normal no.
2. «Connect» abre el navegador del sistema en Last.fm; la tarjeta muestra la espera con los tres botones.
3. Autorizar en Last.fm: el navegador muestra la página neutra de Melora y la app pasa **sola** a «Connected as
   <tu usuario>»; Perfil/Ajustes y Home cambian sin reiniciar.
4. Sin `MELORA_PUBLIC_URL`: autorizar y volver a la app; pasa sola en ≤ 30 s, o al pulsar «I've authorized».
   Pulsarlo **antes** de autorizar dice «Not authorized yet» y sigue esperando.
5. «Open again» vuelve a la misma página de Last.fm; «Cancel» vuelve a «Connect».
6. Con un segundo usuario de Melora, vincular la **misma** cuenta de Last.fm: aviso de que ya está vinculada a otro
   usuario de este servidor, sin decir cuál.
7. «Disconnect»: confirmación con el texto de D-66; tras desvincular, enlace a gestionar apps en Last.fm; nunca
   «Access revoked».
8. Ventajas en «Coming soon», sin «Recently scrobbled»; «Powered by Last.fm» abre last.fm.
9. Con «reducir movimiento»: sin animaciones; el lector de pantalla anuncia la espera y el resultado.

## 8. Fuera de M21

Scrobbling, Now Playing, loved y «Recently scrobbled» (M22); recomendaciones y mixes (M23); detectar revocación con
error 9 (M22; el estado `auth_error` ya existe); credenciales en Administración y cifradas en base (M24b); deep link
de vuelta (D-288.3); rotación de claves y recifrado; gestor adaptativo de presupuesto D-67.
