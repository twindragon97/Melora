# ADR-0033 — Vincular Last.fm: credenciales, cifrado de campos, datos y *callback* (M21)

- Estado: **Aceptada**, 2026-10-29 (D-289), con la enmienda DM-3 de la spec de M21: `lastfm_link_pending` gana `outcome` y `finished_at`, y sus columnas `token_*` pasan a anulables con un `CHECK`.
- Alcance: **sólo las decisiones de arquitectura** de M21. Contrato HTTP exacto, textos, pantallas, códigos de error y
  pruebas van a la especificación de M21 (encargo aparte).
- Fuentes: D-288 (alcance), D-15, D-17, D-24, D-29, D-43, D-50, D-65, D-66, D-67, D-105 en
  `docs/discovery/open-questions.md`; `docs/research/lastfm-link-2026-10.md` (verificación del 2026-10-29);
  `docs/discovery/m21-lastfm-link-inventory.md` §1 filas 25-34 y §2; ADR-0006 §10-§13, ADR-0011 §6, ADR-0012 §2-§3.
- Migración que implica: **0044** (la siguiente libre; las anteriores son inmutables).
- Dependencias nuevas: **`cryptography`** (servidor) y **`url_launcher`** (cliente).

## Enmiendas a ADR-0012 (resumen, para no tener que releerla)

| Dónde | Decía | Pasa a |
|---|---|---|
| §2, l.97 | `api_key` y `shared_secret` son configuración de instancia **cifrada con `k_instance_secrets`** | En M21 son **variables de entorno** del contenedor (§1 de esta). El cifrado en base con `k_instance_secrets` llega con la UI de administración de M24b |
| §3, l.106 y l.119 | Se persiste sólo el **hash** del token | Hash para buscar **y** token cifrado con `k_user_secrets`, porque el botón «Ya he autorizado» y el sondeo necesitan el token en claro para `auth.getSession` (§3.2) |
| §3, l.109 / l.132 | La URL de *callback* **debe ser registrable por el admin**; `cb` distinto del registrado [NO VERIFICADO] | `cb` por petición es **oficial** (research §1.2.1). El admin **no** necesita registrar la URL exacta; el `cb` se construye desde `MELORA_PUBLIC_URL` (§5) |
| §3, l.113 | Se guarda `sk` + `name` + `subscriber` | Se guarda `sk` + `name`. `subscriber` no tiene consumidor en M21-M23 y no se guarda (se añade si alguien lo necesita) |
| §3, l.121-122 | Respuesta genérica de error en los tres casos de fallo | Una **misma página HTML neutra** para éxito y fallo (§4) |

Lo que **no** cambia: no es OAuth 2.0; flujo híbrido desktop + `cb` + *fallback*; token de 60 min de un solo uso;
`sk` sin caducidad ni *refresh*; error 9 ⇒ `auth_error` de ese usuario, `[INFERENCIA]` hasta M14 (enmienda ADR-0034 / §6, 2026-10-30); una cuenta de API por instancia; HTTPS
obligatorio hacia Last.fm (§1 de ADR-0012; que `auth.getMobileSession` exija HTTPS es irrelevante: no se usa).

## Contexto

El inventario (§1 filas 27-30, §2) deja cuatro huecos «missing backend contract»: credenciales de instancia, cifrado
de la `sk`, *callback* público y URL pública. Hechos medidos:

- `platform/keyring.py:93-94` ya deriva `k_instance_secrets` y `k_user_secrets`, pero **no** hay cifrado AEAD de
  campos (`keyring.py:10-16`: «no tienen consumidor hasta M13/M21»). M21 es su primer consumidor.
- `cryptography` **no** está en `MeloraServer/pyproject.toml` ni en `uv.lock`. La biblioteca estándar de Python no
  tiene AEAD. El HKDF del llavero se escribió con `hmac` precisamente porque no había otro uso (`keyring.py:111-115`).
- `load_keyring` decide «primer arranque o llavero perdido» con `read_versions_in_use`, que **hoy sólo lee
  tombstones** (`read_tombstone_key_versions`, llamado en `entrypoints/api_entrypoint.py:258` y `entrypoints/cli.py:248`).
- La detección de **clave equivocada** ya existe (`keyring_check`, migración 0010; `check_value` en `keyring.py:222`).
- ADR-0011 §6 **ya lista** `GET /api/v1/integrations/lastfm/callback` a 20/min por IP (l.171). Lo que falta es el
  código: se retiró de `PUBLIC_ENDPOINTS` en M5 (`interfaces/http/public_endpoints.py:22-34`), con huecos en
  `session_enforcement.py:33` y el anuncio `lastfm.callback` en `routes/server.py:53`.
- No hay ajuste de URL pública en `platform/config.py`. Sí hay patrón para secretos por entorno: `_require` y
  `discard_env_variable` (`config.py:264-279`), usado con las contraseñas de rol de la base.
- SSE: `realtime/hub.py:76-83` define los tipos de evento; M20 añadió `playlist_import.changed` (efímero, sólo ids y
  estado, el cliente relee).

## Decisión

### 1. Credenciales de instancia: variables de entorno en M21

`MELORA_LASTFM_API_KEY` y `MELORA_LASTFM_SHARED_SECRET`, leídas por `platform/config.py` en **api y worker**.

- **Las dos o ninguna.** Una sola definida ⇒ `ConfigurationError` y el proceso no arranca (un servidor medio
  configurado que «funciona» es peor que uno que se niega). Ninguna ⇒ Last.fm **no configurado**: el servidor arranca,
  no anuncia la función y el cliente muestra el botón desactivado (D-288.4).
- `shared_secret` es secreto: se lee y se saca del entorno con `discard_env_variable`, igual que las contraseñas de
  rol. Vive en un objeto con `repr=False`. Nunca en log, traza, error ni respuesta. `api_key` **no** es secreto (viaja
  en la URL de autorización), pero tampoco se devuelve en la API salvo dentro de esa URL.
- Validación de forma al arrancar (no vacías, sin espacios); **no** se comprueba contra Last.fm al arrancar (no se
  hace red en el arranque). Una clave inválida aparece como error de `auth.getToken` (código 10 / 26)
  [a verificar en la pieza: códigos exactos en `/api/errorcodes`] y se expone como estado `auth_error` de instancia.

**Alternativas.** (a) **Configuración cifrada en base con `k_instance_secrets`** (lo que decía ADR-0012): exige
tabla, AEAD, un camino para escribirla y la UI de M24b, que no existe; sin UI, el operador tendría que escribir en la
base con un comando, que es peor que una variable. (b) **Fichero montado** (`*_FILE`, como la clave maestra): más
seguro que el entorno frente a `docker inspect`, pero ninguna otra credencial de proveedor lo usa hoy; se deja como
mejora si el owner lo pide. **Elegida (entorno)** porque es como se configura todo el servidor, cuesta una lectura y
no cierra la puerta a M24b: cuando llegue, el valor cifrado en base **tiene precedencia** sobre el del entorno, en el
mismo cargador, y el entorno queda como *seed* para quien no use la UI. El cargador devuelve un único objeto de
credenciales; M24b cambia de dónde sale, no quién lo consume.

Implicación de seguridad aceptada: quien puede leer el entorno del contenedor ya puede leer la clave maestra, así que
la variable no amplía la superficie de confianza (ADR-0006 §10, D-29: los secretos de instancia siguen separados de
los de usuario porque los de usuario van cifrados con otra subclave).

### 2. Cifrado AEAD de campos: AES-256-GCM con `cryptography`

**Primera implementación del proyecto.** Un módulo de plataforma (`platform/field_encryption.py`
[nombre a fijar en la pieza]) con dos funciones, cifrar y descifrar, que reciben el llavero, el propósito y la
identidad del campo. Nada más: ni caché de claves, ni rotación, ni recifrado.

- **Algoritmo:** AES-256-GCM (`cryptography.hazmat.primitives.ciphers.aead.AESGCM`), clave = subclave del propósito
  derivada con HKDF (`Keyring.derive`, 32 bytes), **nonce aleatorio de 96 bits** por cifrado (`os.urandom(12)`).
  Con volúmenes de una instancia doméstica (una `sk` por usuario) el límite de 2^32 nonces aleatorios por clave está
  a muchos órdenes de distancia.
- **Formato guardado:** una columna `bytea` = `0x01 ‖ nonce(12) ‖ ciphertext+tag(16)`. El primer byte es la versión
  del **formato** (no de la clave), congelada como las etiquetas de `KeyPurpose`. La `key_version` va en **columna
  propia** junto al ciphertext, porque `read_versions_in_use` necesita leerla con SQL.
- **AAD:** cadena UTF-8 congelada `melora.field.v1|<tabla>|<columna>|<id de fila>|<key_version>`. Mover un
  ciphertext a otra fila, otra columna u otra tabla, o reetiquetar su versión, hace fallar el descifrado. Por eso el
  id de la fila se conoce **antes** del `INSERT` (se usa el `user_id` o se genera el id en la aplicación).
- **Propósito:** `k_user_secrets` para todo lo de M21 (la `sk` y el token pendiente). `k_instance_secrets` queda para
  M24b.
- **Si falta la clave:** ya está cubierto y se reutiliza, no se redecide. Llavero ausente con estado que depende de
  él ⇒ el servidor no arranca (D-91, `load_keyring`); clave **distinta** ⇒ no arranca (`keyring_check`); versión
  ausente ⇒ `KeyringUnavailableError`. **Condición obligatoria de esta ADR:** `read_versions_in_use` pasa a leer
  también `DISTINCT key_version` de las dos tablas nuevas (§3), en `api_entrypoint.py` **y** `cli.py`. Sin eso, un
  backup restaurado sin llavero y sin tombstones generaría una clave nueva en silencio y dejaría todas las `sk`
  indescifrables: exactamente lo que D-91 prohíbe. [a verificar en la pieza: si el worker carga el llavero por el
  mismo camino.]
- **Descifrado que falla en caliente** (`InvalidTag`): no se recupera ni se reintenta. Se registra el **hecho**
  (tabla, columna, id, versión; nunca bytes) y la operación falla; el vínculo **no** se borra solo. Es un fallo de
  integridad del servidor, no una revocación del usuario.
- **Rotación:** el llavero ya tiene la forma `{versión: clave}`; cifrar siempre con la activa y descifrar con la
  anotada basta para que una rotación futura funcione. El comando de rotación y el recifrado quedan **fuera de M21**.
- **HKDF no se migra** a `cryptography`: sus vectores están congelados y probados (`test_keyring.py`); cambiar la
  implementación no compra nada.

**Alternativas.** ChaCha20-Poly1305 (misma biblioteca; sin ventaja con AES-NI en x86-64), PyNaCl/libsodium
(`SecretBox`, XSalsa20: buena, pero otra dependencia nativa sin otro uso y sin AAD en `SecretBox`), escribir AEAD a
mano (prohibido). **`cryptography`**: la biblioteca de referencia de PyPA, ruedas manylinux con OpenSSL dentro, la
usa ya el ecosistema (`httpx` puede traerla en extras). Rango de versión: el mayor vigente
[a verificar en la pieza con `uv add`; fijar `>=N,<N+1` como el resto]. Va con comentario de motivo en
`pyproject.toml`, como las demás.

### 3. Modelo de datos (migración 0044)

#### 3.1 `lastfm_link` — vínculo vigente, uno por usuario

| Columna | Contenido |
|---|---|
| `user_id` | PK, FK `app_user` `ON DELETE CASCADE`. Es también el id de fila del AAD |
| `lastfm_username` | `name` de `auth.getSession`, tal cual lo devuelve Last.fm |
| `lastfm_username_key` | forma normalizada para la unicidad; **UNIQUE** ⇒ una cuenta de Last.fm por servidor (D-288.6). Si Last.fm trata los nombres sin distinguir mayúsculas, `lower()`; [a verificar en la pieza] |
| `session_key_ciphertext` | `bytea`, formato §2 |
| `session_key_key_version` | `integer`, CHECK `>= 1` |
| `status` | `linked` \| `auth_error` — tupla literal `_LASTFM_LINK_STATUSES` (prueba de arquitectura) |
| `linked_at`, `status_changed_at` | `timestamptz` |

- «No vinculado» es **ausencia de fila**. Desvincular (D-66) = `DELETE` de la fila (la `sk` desaparece con ella) más
  lo que ADR-0012 §10 diga para datos derivados, que en M21 no existían. Desde M22 existen: en la transacción de `unlink`
  se borran las filas del usuario en cualquier estado, y sin envío final (enmienda ADR-0034 / D-293.11, 2026-10-30).
- Conflicto de D-288.6: la violación del UNIQUE se traduce a un resultado «ya vinculada a otro usuario de este
  servidor» **sin decir a cuál**; la `sk` obtenida se descarta sin guardarse. Revela a un usuario del mismo servidor
  que esa cuenta de Last.fm ya está en uso aquí: aceptado por D-288.6.
- `auth_error` lo pone el worker en M22, con el GRANT por columnas de la 0045 y la guarda `status = 'linked' AND linked_at`
  leído al reclamar; que sea el error 9 quien lo dispare es `[INFERENCIA]` hasta M14 (enmienda ADR-0034 / §1, §6, 2026-10-30).
  En M21 sólo existía el estado.

#### 3.2 `lastfm_link_pending` — vinculación en curso, una por usuario

| Columna | Contenido |
|---|---|
| `user_id` | PK, FK `app_user` `ON DELETE CASCADE`: un pendiente por usuario; pedir otro **sustituye** al anterior |
| `token_hash` | `bytea` UNIQUE, SHA-256 del token. Lo usa el *callback* para encontrar la fila |
| `token_ciphertext`, `token_key_version` | el token cifrado (§2, AAD con `user_id`). Lo necesitan «Ya he autorizado» y el sondeo, que llaman a `auth.getSession` con el token en claro |
| `created_at`, `expires_at` | `expires_at = created_at + 60 min` (vida del token en Last.fm, oficial) |
| `next_poll_at` | para el sondeo (§5) |

- **Consumo atómico de un solo uso:** `DELETE … WHERE token_hash = :h AND expires_at > now() RETURNING …` (o por
  `user_id` desde el botón/sondeo). Quien obtiene la fila es el único que llama a `auth.getSession`; callback, botón y
  sondeo no pueden duplicar la vinculación. Si `getSession` devuelve 14 (aún sin autorizar) en el botón o el sondeo,
  la fila se **reinserta** o, mejor, se usa `SELECT … FOR UPDATE SKIP LOCKED` y sólo se borra al tener éxito
  [mecanismo exacto a fijar en la spec; el invariante es «una sola llamada con éxito por token»].
- Caducados: se ignoran en la lectura y se purgan con el scheduler existente [a verificar en la pieza cuál].
- **¿Un `state` anti-CSRF aparte?** **No.** El token lo genera el servidor (`auth.getToken`), es de un solo uso, vive
  60 min y queda ligado a `user_id` en esta tabla: **es** el estado. Un `state` propio en el `cb` viajaría por el mismo
  canal (la URL de autorización) y lo conocería exactamente la misma gente, así que no añade nada; además el diseño
  de ADR-0012 no depende de que Last.fm conserve parámetros del `cb` (que conserve la *query* es oficial; que valide
  el `cb` contra el dominio registrado, no). **Riesgo residual aceptado y documentado:** un usuario de la misma
  instancia puede iniciar una vinculación y enviar la URL a otra persona; si esta autoriza, su cuenta de Last.fm queda
  ligada al Melora del atacante. Es inherente al flujo desktop de Last.fm (nada ata la autorización al navegador que
  la inició); mitigación: la página de Last.fm muestra el nombre de la aplicación y la víctima ve y revoca la app en
  *Settings → Applications*. Requiere ingeniería social y ser usuario del mismo servidor.

#### 3.3 Puntos de contacto obligatorios de la migración

- Las dos tablas referencian `app_user`: añadirlas al `TRUNCATE` de `tests/integration/test_owner_bootstrap.py` y a
  `USER_SCOPED_TABLES`.
- `identity/user_deletion.py:99` («no hay Last.fm todavía»): el borrado de usuario purga ambas (el CASCADE lo hace;
  la purga se nombra en el registro de borrado, D-24).
- `read_versions_in_use` (§2).
- Auditoría de vincular/desvincular **sin** identidad de Last.fm (D-105, ADR-0006 §13).
- La pieza que añade 0044 ejecuta la batería de integración **completa** (`.claude/rules/server.md`).

### 4. *Callback* público

- **No se amplía la lista cerrada:** ADR-0011 §6 ya contiene `GET /api/v1/integrations/lastfm/callback`, 20/min por
  IP. Se **restaura en código** la entrada que §6 ya tiene (`PUBLIC_ENDPOINTS`, `session_enforcement.py:33`), y AT-4/AT-6
  siguen eximiendo sólo por pertenencia a la lista.
- **Enmienda a ADR-0011 §6 (forma de la respuesta):** es el único endpoint público que responde `text/html`, no JSON,
  porque lo abre un navegador. Responde **siempre `200` con la misma página estática neutra** («Vuelve a Melora»),
  haya ido bien o mal: token ausente, desconocido, caducado, ya usado, o vinculación con éxito. El resultado lo ve el
  usuario en la app (SSE §6 o relectura autenticada). Los tres casos de fallo son sólo base de datos y tardan lo
  mismo; el éxito tarda más (llama a Last.fm), pero eso sólo lo puede medir quien ya tiene un token válido.
- Cabeceras: `Cache-Control: no-store`, `Referrer-Policy: no-referrer` (el token va en la URL),
  `Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'`, sin recursos externos, sin datos de usuario.
- **El token no se registra:** el *access log* no debe escribir la *query string* de esta ruta
  [a verificar en la pieza: cómo registra uvicorn/el middleware propio la ruta]. Prueba de regresión obligatoria.
- *Rate limit* 20/min por IP con el limitador existente [a verificar en la pieza cuál y si es por proceso].
- `GET` con efectos (consume el token) es aceptado: lo impone el protocolo de Last.fm (redirige con `GET`); el
  efecto está acotado por el token de un solo uso.

### 5. URL pública de la instancia y vuelta sin *callback*

- Ajuste nuevo **`MELORA_PUBLIC_URL`**: URL absoluta `http(s)://host[:puerto][/prefijo]`, validada al arrancar. El
  `cb` = `MELORA_PUBLIC_URL` + `/api/v1/integrations/lastfm/callback`. Una IP de LAN es válida: el redirect lo hace el
  navegador del usuario, no Last.fm (research §2). Con `http://` se arranca con un aviso en el log (el token viajaría
  en claro por la red local; ya es de un solo uso).
- **Nunca** se deriva de la cabecera `Host` de la petición (inyección de cabecera ⇒ `cb` hacia un dominio ajeno).
- **Sin `MELORA_PUBLIC_URL`:** la URL de autorización va **sin `cb`**, no se anuncia `lastfm.callback`, y la vuelta la
  dan el botón «Ya he autorizado» y el sondeo.
- **Sondeo en M21: sí.** D-288.1 pide que la tarjeta «pase sola» a «Vinculado como…», y sin `cb` (fuera de casa, o
  sin URL pública) sólo el sondeo lo consigue; el caso de foo_scrobble (research §4.1) muestra que depender sólo del
  botón deja usuarios atascados. Lo ejecuta el **worker** sobre `lastfm_link_pending.next_poll_at`: como máximo
  1 intento cada 30 s por pendiente, hasta `expires_at`, en la clase P0 (ADR-0012 l.129). El error 14 no es fallo.
  Del API Budget Manager de D-67 **sólo** entra en M21 ese tope fijo. En M22 entran puerta única, disyuntor del 29,
  parada y ritmo fijo interno; reparto y gestor adaptativo, en M23 (enmienda ADR-0034 / §2, D-295.1, 2026-10-30).
- Anuncio en el handshake (`server_features[]`): la función de vincular cuando hay credenciales; `lastfm.callback`
  sólo si además hay `MELORA_PUBLIC_URL` [nombres exactos a verificar en `routes/server.py:53`]. A Owner/Admin se le
  dice qué variables faltan (D-288.4) por la API autenticada, nunca en el handshake público.

### 6. Aviso al cliente por SSE

Se usa el evento **ya nombrado por ADR-0012** (l.114, l.136, l.396): `account.link_changed { provider: "lastfm",
state }`, con `state` ∈ `linked` | `unlinked` | `auth_error` | `failed` (este último para pendiente caducado o
conflicto de D-288.6; [conjunto final en la spec]). Constante junto a `PLAYLIST_IMPORT_CHANGED` en `realtime/hub.py`.
Mismo patrón que M20: efímero, **sin datos** (ni nombre de usuario de Last.fm), entregado **sólo a las sesiones del
dueño** [mecanismo de entrega por usuario a verificar en la pieza]; el cliente relee el estado con su sesión y, al
reconectar, relee siempre (D-15). Lo emiten el *callback*, el botón, el sondeo y la desvinculación.

### 7. Cliente: `url_launcher`

Se añade `url_launcher` (paquete **oficial** de flutter.dev, mismo criterio que ADR-0030) para abrir la URL de
autorización en el **navegador del sistema** (`LaunchMode.externalApplication`), nunca en un WebView propio: la
sesión de Last.fm del usuario no debe pasar por una vista que Melora controle. El cliente no construye la URL ni
conoce el secreto: abre la que le da el servidor, y comprueba que es `https://www.last.fm/` antes de abrirla.
Versión [a verificar en la pieza].

## Queda para la especificación

Rutas y cuerpos autenticados (iniciar, «Ya he autorizado», estado, desvincular, estado de instancia para admin),
textos y estados de la tarjeta (D-288.1/.4/.7/.8), códigos de error, mecanismo exacto de reintento del pendiente tras
error 14, purga de caducados, retirada del panel de demo «Force Last.fm state», y el plan de pruebas (incluidas las de
no-filtración de `sk`, `shared_secret` y token en logs y respuestas, y la de `read_versions_in_use`).

## Consecuencias

- **Positivas:** primer AEAD de campos reutilizable por M24b y por cualquier secreto futuro; ningún secreto nuevo en
  claro en la base; M21 funciona con y sin URL pública; ninguna ampliación de la superficie pública más allá de lo que
  ADR-0011 ya preveía.
- **Negativas:** dependencia nativa nueva (`cryptography`); el sondeo añade un trabajo periódico al worker; el riesgo
  residual de §3.2 (vinculación cruzada por ingeniería social) queda aceptado, no resuelto; las credenciales de
  instancia en el entorno son visibles para quien inspeccione el contenedor hasta M24b.

## Validación / revisión

- Last.fm publica un parámetro de estado o valida el `cb` ⇒ revisar §3.2.
- M24b ⇒ las credenciales pasan a base cifrada con `k_instance_secrets`, con precedencia sobre el entorno (§1).
- Se añade una segunda versión al llavero ⇒ el encargo de rotación decide el recifrado; el formato de §2 ya lo admite.
