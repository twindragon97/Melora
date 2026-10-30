# Last.fm oficial, área A: autenticación, firma, transporte y errores

> **Fecha de verificación: 2026-10-30.** Autor: `integration-researcher`. Sin credenciales, sin llamadas a la API y sin
> abrir `.env`. Sólo lectura de páginas públicas y del repositorio.
> Fuera de alcance, cubierto por otros encargos: reglas de scrobbling, loved/user/library, condiciones/catálogo.

## 0. Cómo leer este documento

**Limitación de la herramienta, importante.** `WebFetch` no entrega la página: la pasa por un modelo que **se negó a
reproducirlas enteras** y devolvió resúmenes. Por eso pedí fragmentos concretos a cada página. Consecuencias:

- Las citas son **«literal oficial (vía extracción)»**: fragmentos cortos devueltos por ese modelo, no copia directa del
  HTML. Son fiables para decidir, pero **una coma o una errata pueden diferir**. Antes de citar una frase en un contrato
  conviene abrir la página.
- Los «**ausente**» son afirmaciones del extractor sobre la página. Tienen menos fuerza que una cita.
- Ninguna tabla de esta página sale de memoria: lo que no se pudo leer está en §8.

Marcas: **[OFICIAL]** literal vía extracción · **[INFERENCIA]** razonamiento mío · **[MEDIDO]** comprobado en este
proyecto (M21, prueba del owner) · **[TERCERO]** fuente no oficial · **[AUSENTE]** el extractor no lo encontró.

Páginas leídas: `/api`, `/api/intro`, `/api/authentication`, `/api/authspec`, `/api/desktopauth`, `/api/webauth`,
`/api/mobileauth`, `/api/rest`, `/api/errorcodes`, `/api/show/auth.getToken`, `/api/show/auth.getSession`,
`/api/show/auth.getMobileSession`, y por enlace o comparación `/api/xmlrpc`, `/api/scrobbling` (sólo gestión de errores),
`/api/show/track.scrobble` (sólo firma y errores), `/api/show/track.love` (sólo errores).

---

## 1. Hallazgos que cambian la implementación

| # | Hallazgo | Fuente oficial | Dónde nos afecta |
|---|---|---|---|
| H1 | **Last.fm no recibe un `User-Agent` nuestro**, y la doc lo pide en todas las peticiones | [/api/intro](https://www.last.fm/api/intro) | `lastfm_client.py:79-80` |
| H2 | **El error 4 tiene varios significados** según la página, y código y especificación lo tratan distinto | [auth.getSession](https://www.last.fm/api/show/auth.getSession), [errorcodes](https://www.last.fm/api/errorcodes) | `lastfm_client.py:51`, `lastfm.md:288` |
| H3 | **Errores permanentes se tratan como temporales:** 2, 3, 5, 6, 7 y 27 caen en `UNAVAILABLE` y se reintentan cada 60 s; un 400 sin cuerpo legible también | [/api/scrobbling](https://www.last.fm/api/scrobbling) | `lastfm_client.py:168-169,181`, `link_service.py:65,249` |
| H4 | **Las páginas se contradicen sobre reintentar** (8 y 29). M22 debe decidirlo por escrito | §6.3 | `lastfm.md:267,571-572` |
| H5 | **Ninguna página oficial une la revocación al error 9.** Es una inferencia nuestra escrita como oficial | [/api/webauth](https://www.last.fm/api/webauth), [errorcodes](https://www.last.fm/api/errorcodes) | `lastfm.md:71`, `lastfm-link-2026-10.md:92` |
| H6 | **El 9 hoy es «token inválido»** en el cliente; con scrobbling significa «sesión revocada, afecta al usuario» y necesita categoría propia | [/api/scrobbling](https://www.last.fm/api/scrobbling) | `lastfm_client.py:50-51` |
| H7 | **La firma con arrays exige orden ASCII**, dato que la especificación no recoge. `sign_params` ya lo cumple, pero **ninguna prueba lo fija** | [track.scrobble](https://www.last.fm/api/show/track.scrobble) | `lastfm.md:41`, `lastfm_client.py:83-88`, `test_lastfm_client.py` |
| H8 | **La firma con no-ASCII nunca se ha ejercitado de verdad:** en M21 sólo viajan claves y tokens ASCII. Con M22 viajarán nombres de artistas | [/api/intro](https://www.last.fm/api/intro), [/api/authspec](https://www.last.fm/api/authspec) | `lastfm_client.py:88,139` |
| H9 | **Enviamos `cb` junto con `token`, combinación que ninguna página documenta**, y varios documentos siguen presentándolo como vía viable | §3 | `lastfm_client.py:125-129`, `lastfm.md:95,97` |
| H10 | **La especificación sigue diciendo que ninguna página oficial menciona HTTPS.** Es falso | [/api/mobileauth](https://www.last.fm/api/mobileauth), [/api/authspec](https://www.last.fm/api/authspec) | `lastfm.md:56,398` |

---

## 2. Los tres flujos

### 2.1 Lo que dicen las páginas

| Flujo | Pasos | Literal oficial (vía extracción) | Fuente |
|---|---|---|---|
| **Web** | Navegador a `/api/auth/?api_key=…[&cb=…]` → Last.fm redirige con `token` → `auth.getSession` | *"Last.fm will redirect to your callback url, supplying an authentication token as a GET variable."* | [authspec §3.2](https://www.last.fm/api/authspec) |
| **Escritorio** | `auth.getToken` firmado → navegador a `/api/auth/?api_key=…&token=…` → `auth.getSession` | *"the browser-based process is over and the user is asked to close their browser and return to your application."* | [desktopauth §3](https://www.last.fm/api/desktopauth) |
| **Móvil** | `auth.getMobileSession` con usuario y contraseña | *"This authentication how-to is for standalone mobile devices only."* · *"This webservice has to be called via POST and HTTPS. It will fail if you try to use it via GET or HTTP."* | [mobileauth](https://www.last.fm/api/mobileauth) |

Otros literales relevantes:

- `auth.getToken`: *"Web applications do not need to use this service."* — [auth.getToken](https://www.last.fm/api/show/auth.getToken)
- Elegir camino: se admite un *"different authentication path from the obvious"*, con el ejemplo *"a mobile app could well use the desktop path if there's a web browser on the device."* — [authentication](https://www.last.fm/api/authentication)
- `auth.getMobileSession`: *"Only suitable for standalone mobile devices."* · `password`: *"The password in plain text."* · `username`: *"The last.fm username or email address."* — [auth.getMobileSession](https://www.last.fm/api/show/auth.getMobileSession)
- `authToken` obsoleto: `authToken = md5(username + md5(password))`, *"support for authToken will be removed in the future."* — misma página.
- Contradicción menor: `/api/mobileauth` describe `username` como *"The last.fm username."*; la página del método admite también correo.

### 2.2 Cuál corresponde a Melora **[INFERENCIA]**

Melora es un servidor con clientes. Guarda la `sk` y el secreto en el servidor, y cada usuario autoriza desde el
navegador de su dispositivo.

| Flujo | ¿Encaja? | Por qué |
|---|---|---|
| Escritorio | **Sí, es el que corresponde.** Es el elegido y el medido | El servidor obtiene el token antes de abrir el navegador, así que `token → usuario` queda en nuestra base. La doc avala usarlo desde móvil si hay navegador |
| Web | No como principal | Exige que el navegador alcance el servidor y no hay `state` **[AUSENTE en `/api/webauth`]**: el `token` llegaría sin indicar qué usuario de Melora inició el flujo |
| Móvil | No | La contraseña de Last.fm pasaría por MeloraServer. La doc lo limita a dispositivos independientes |

Salvedad: el flujo de escritorio está pensado para una aplicación de escritorio, y aquí lo ejecuta un servidor. **Ninguna
página habla de este reparto.** Funciona **[MEDIDO, D-291]**, pero no está descrito.

---

## 3. `cb`, Callback URL de la cuenta y por qué no redirige

### 3.1 Literales

| Afirmación | Literal oficial (vía extracción) | Fuente |
|---|---|---|
| Callback URL de la cuenta, web | *"You will also need to set up a callback url which our authentication service will redirect to in Section 4."* | [webauth §1](https://www.last.fm/api/webauth) |
| Lo mismo en la especificación | *"You must also configure a callback URL which will be used in Section 3.2 below."* (bajo «2.1 Web-based Authentication») | [authspec §2.1](https://www.last.fm/api/authspec) |
| `cb` por petición | *"You can optionally specify a callback URL that is different to your API Account callback url."* · ejemplo `http://www.last.fm/api/auth/?api_key=xxx&cb=http://example.com` | [webauth §2.1](https://www.last.fm/api/webauth) |
| Forma del retorno | `<callback_url>/?token=xxxxxxx`, y si hay query, *"token variable will be appended"* como `<callback_url>&token=xxxxxxx` | [webauth §3](https://www.last.fm/api/webauth) |
| Escritorio, paso 1 | *"You will also need to set up a callback url which our authentication service will redirect to in Section 4."* | [desktopauth §1](https://www.last.fm/api/desktopauth) |
| Escritorio, §3 y §4 | §3: el usuario cierra el navegador y vuelve. §4 sólo describe `auth.getSession`: **sin redirección ni callback** | [desktopauth](https://www.last.fm/api/desktopauth) |
| `cb` en escritorio | **[AUSENTE]**, y también ausente en `/api/authspec` | desktopauth, authspec |

### 3.2 Por qué medimos que no redirige

**[MEDIDO, D-290, `open-questions.md:4547-4550`]** Con la Callback URL de la cuenta puesta, en el flujo de escritorio la
URL se queda en `/api/auth`.

**[OFICIAL]** Eso coincide con lo que describe el flujo: *"asked to close their browser and return to your application"*.

**La documentación oficial se contradice a sí misma, y de ahí puede venir la confusión:**

1. `desktopauth §1` promete una redirección «in Section 4», y su §4 no describe ninguna. La frase es idéntica a la de
   `webauth §1` **[INFERENCIA: texto copiado de la guía web]**.
2. `authspec §4.3`, en el flujo de escritorio, dice que el token se ha *"received at your callback url as a GET variable"*,
   mientras su §4.2 pide cerrar el navegador. **[INFERENCIA: también copiado de §3.3.]**

**[INFERENCIA]** Last.fm distingue los flujos por la presencia de `token` en `/api/auth`. Es coherente con la medición,
pero ninguna página lo afirma.

**Lo que la medición no registra:** D-290 habla de la Callback URL de la cuenta y no dice si la URL llevaba `cb`. El
paquete de prueba indicaba poner `MELORA_PUBLIC_URL` (`m21-test-package.md:43`), así que **probablemente** sí, y entonces
tampoco `cb` redirige. Sin confirmar: habría que medirlo con `cb` a la vista si alguna decisión dependiera de ello.

---

## 4. Vida del token y de la `sk`

| Dato | Literal oficial (vía extracción) | Fuente |
|---|---|---|
| Validez del token | *"They are valid for 60 minutes from the moment they are granted and can only used once"* · *"(they are consumed when a session is created)."* | [authspec §6.1](https://www.last.fm/api/authspec) |
| Alcance del token | *"Authentication tokens are API account specific."* | [authspec §6.1](https://www.last.fm/api/authspec) |
| Forma del token | *"A 32-character ASCII hexadecimal MD5 hash returned by step 1 of the authentication process"* | [auth.getSession](https://www.last.fm/api/show/auth.getSession) |
| Vida de la `sk` | *"Session keys have an infinite lifetime by default."* | authspec, webauth, desktopauth, mobileauth |
| Revocación | *"Users are able to revoke privileges for your application on their Last.fm settings screen, rendering session keys invalid."* | webauth, desktopauth, authspec |
| Llamada autenticada | `sk`, `api_key`, `api_sig`, todos *(Required)* | [authspec §7](https://www.last.fm/api/authspec) |
| Escritura | *"All write services require authentication."* | [authentication](https://www.last.fm/api/authentication) |

**Cómo se detecta la revocación:** **no hay página oficial que lo diga.**

- Error 9: *"Invalid session key - Please re-authenticate"* ([errorcodes](https://www.last.fm/api/errorcodes)).
- Para scrobbles, *"this lfm error code indicates that the client should reauthenticate to get a new session key before
  retrying the request"* ([scrobbling](https://www.last.fm/api/scrobbling)).
- **[INFERENCIA]** Que una `sk` revocada dé 9, y no 4 (*"You do not have permissions"*), es lo razonable y no está escrito.
  **Nunca se ha medido en este proyecto.** Revocar una sesión de prueba en una prueba de M22 lo zanja.
- **[AUSENTE]** Método para validar o revocar una `sk`, aviso de revocación, `refresh`, `state`. **[INFERENCIA]** Sólo se
  detecta al usar la `sk`.

**Matices que suelen perderse **[INFERENCIA]**:**

- *"by default"* deja abierta la puerta a sesiones con caducidad; ninguna página describe cuáles. No conviene escribir «no
  caduca nunca».
- *"from the moment they are granted"* no aclara si el reloj arranca al emitirlo o al autorizarlo. Con el TTL de 3600 s
  contado desde `auth.getToken` (`link_store.py:32`) estamos en el caso prudente.
- El sondeo repetido de `auth.getSession` mientras llega 14 **no está descrito** en ninguna página, ni permitido ni
  prohibido. Funciona **[MEDIDO]**, y la doc sólo dice que el token se consume *al crear la sesión*.

---

## 5. Firma, transporte y formatos

### 5.1 Algoritmo de `api_sig`

| Paso | Literal oficial (vía extracción) | Fuente |
|---|---|---|
| Orden y forma | *"ordering the parameters sent in your call alphabetically by parameter name and concatenating them into one string using a `<name><value>` scheme."* | [authspec §8](https://www.last.fm/api/authspec) |
| Exclusiones | *"You must not include the format and callback parameters."* | [authspec §8](https://www.last.fm/api/authspec) |
| Codificación | *"Ensure your parameters are utf8 encoded."* | authspec, desktopauth, mobileauth |
| Secreto | *"Now append your secret to this string."* | [authspec §8](https://www.last.fm/api/authspec) |
| Hash | *"generate an md5 hash of the resulting string"*, *"a 32-character hexadecimal md5 hash."* | [authspec §8](https://www.last.fm/api/authspec) |
| Vector | `md5("api_keyxxxxxxxxxxmethodauth.getSessiontokenyyyyyyilovecher")` | [authspec §8](https://www.last.fm/api/authspec) |
| **Arrays** | *"Extra care should be taken while calculating the signature when using array notation as the parameter names MUST be sorted according to the ASCII table (i.e., artist[10] comes before artist[1])."* | [track.scrobble](https://www.last.fm/api/show/track.scrobble) |

**Sólo en `track.scrobble`** aparece la regla ASCII; las guías dicen *alphabetically*.

**[INFERENCIA]** Consecuencias, comprobadas a mano sobre los códigos de carácter:

- `artist[10]` antes que `artist[1]`, porque `0` (0x30) < `]` (0x5D). Es el ejemplo oficial.
- `albumArtist[0]` antes que `album[0]`, y `trackNumber[0]` antes que `track[0]`, porque las mayúsculas (`A` 0x41, `N` 0x4E)
  van antes de `[` (0x5B). **Un orden sin distinguir mayúsculas lo haría al revés y fallaría con 13.**
- Python `sorted()` sobre `str` ordena por punto de código, que coincide con ASCII en estas claves.

**[AUSENTE]** `raw` no aparece entre los excluidos. **[INFERENCIA]** Si alguna vez se envía, se firma. Tampoco se documenta
la normalización Unicode (NFC/NFD), ni qué hacer con parámetros vacíos: firmar **exactamente** los bytes que se envían y
no mandar opcionales vacíos es lo prudente.

### 5.2 Verbo y transporte

| Tema | Literal oficial (vía extracción) | Fuente |
|---|---|---|
| Raíz | *"The API root URL is located at http://ws.audioscrobbler.com/2.0/"* | [intro](https://www.last.fm/api/intro), [rest](https://www.last.fm/api/rest) |
| Requeridos | `api_key` y `method`, *"expressed as package.method"* | [rest](https://www.last.fm/api/rest) |
| Escritura | *"you will need to submit your request as an HTTP POST request."* · *"With all parameters (including the 'method') sent in the POST body."* | [rest](https://www.last.fm/api/rest) |
| Lectura | La página **nunca dice «GET»**; sólo da URL de ejemplo con *query* | [rest](https://www.last.fm/api/rest) |
| `auth.getToken` / `auth.getSession` | **[AUSENTE]** verbo. El ejemplo de `getToken` es una URL con *query* | páginas de método |
| HTTPS | Sólo para móvil: *"This call must be a POST made over HTTPS."* | [authspec §5](https://www.last.fm/api/authspec) |
| HTTPS en el resto | **[AUSENTE]**; todos los ejemplos usan `http://`, incluidos scrobbling y XML-RPC | intro, rest, scrobbling, xmlrpc |
| URL de autorización | `http://www.last.fm/api/auth/?api_key=xxxxxxxxxx&token=yyyyyy` | [authspec](https://www.last.fm/api/authspec) |
| Codificación de URL | *"We assume that you are using an RFC 3986-compliant HTTP client"* · *"pay attention to your url encoding."* · *"Use UTF-8 encoding when sending arguments to API methods."* | [intro](https://www.last.fm/api/intro) |
| `User-Agent` | *"Please use an identifiable User-Agent header on all requests."* | [intro](https://www.last.fm/api/intro) |
| Uso razonable | *"Your account may be suspended if your application is continuously making several calls per second"* · *"try not to hit the API on page load."* Sin número | [intro](https://www.last.fm/api/intro) |
| Comercial o investigación | *"please contact us prior to use"*, `partners@last.fm` | [/api](https://www.last.fm/api) |

### 5.3 Formatos XML y JSON

| Tema | Literal oficial (vía extracción) | Fuente |
|---|---|---|
| Por defecto | *"will respond in Last.fm idiom xml by default."* | [intro](https://www.last.fm/api/intro) |
| JSON | `format=json`. La página describe este parámetro como *"A Last.fm API Key."*: **errata** | [rest](https://www.last.fm/api/rest) |
| JSONP | `callback`: *"A callback function name which will wrap the JSON response."* MIME `application/json` o `text/javascript` | [rest](https://www.last.fm/api/rest) |
| `raw` | *"You can strip the status wrapper from the response by sending a raw=true argument"* | [rest](https://www.last.fm/api/rest) |
| Error XML | `<lfm status="failed"><error code="10">Invalid API Key</error></lfm>` | [rest](https://www.last.fm/api/rest) |
| Error JSON | `{"error": 10, "message": "Invalid API Key"}` | [rest](https://www.last.fm/api/rest) |
| Conversión | Atributos: *"string member values"*. Hijos: miembros de objeto. Texto con atributos: clave `#text`. Repetidos: *"grouped as an array member"* | [rest](https://www.last.fm/api/rest) |
| HTTP | *"a HTTP status of 200 OK does not mean the request was successful."* · *"you must inspect the content of the response"* · ante un 400, *"retrying without modifying the request will always give the same response."* | [scrobbling](https://www.last.fm/api/scrobbling) |
| Registro | *"We recommend that your client logs all failed requests and their responses"* | [scrobbling](https://www.last.fm/api/scrobbling) |
| Respuesta de `auth.getSession` | `<session>` con `<name>`, `<key>`, `<subscriber>` | [auth.getSession](https://www.last.fm/api/show/auth.getSession) |

**[INFERENCIA]** Por la regla de conversión, un nodo repetido aparece como array **sólo si está repetido**: con un único
elemento puede llegar como objeto. Es la trampa típica de esta API en JSON, aunque esta tabla no la confirma con un caso
real. Y los valores llegarían como **cadena**, incluidos números como `subscriber`. **[AUSENTE]** Si un error JSON trae
`error` como número siempre: el ejemplo es numérico.

**[TERCERO]** pylast firma con `sorted(self.params)` y envía por POST a `https://`
([fuente](https://github.com/pylast/pylast/blob/main/src/pylast/__init__.py)). Apoya lo que hacemos; no es evidencia oficial.

---

## 6. Códigos de error

### 6.1 Tabla completa de `/api/errorcodes`

Introducción: *"You may receive one of the following error codes from your webservices request."* El 28 no existe. La
«Lectura» es **[INFERENCIA]** salvo donde se cita.

| Código | Literal en [errorcodes](https://www.last.fm/api/errorcodes) | ¿Dice reintentar? | Lectura para Melora |
|---|---|---|---|
| 1 | *"This error does not exist"* | No | Sin uso |
| 2 | *"Invalid service -This service does not exist"* | No | Permanente: defecto nuestro |
| 3 | *"Invalid Method - No method with that name in this package"* | No | Permanente: defecto nuestro |
| 4 | *"Authentication Failed - You do not have permissions to access the service"* | No | Ver §6.2 |
| 5 | *"Invalid format - This service doesn't exist in that format"* | No | Permanente: defecto nuestro |
| 6 | *"Invalid parameters - Your request is missing a required parameter"* | No | Permanente: defecto nuestro |
| 7 | *"Invalid resource specified"* | No | Permanente |
| 8 | *"Operation failed - Most likely the backend service failed. Please try again."* | **Sí** | Temporal, ver §6.3 |
| 9 | *"Invalid session key - Please re-authenticate"* | Tras reautenticar | Del usuario, no de la instancia |
| 10 | *"Invalid API key - You must be granted a valid key by last.fm"* | No | Configuración de instancia |
| 11 | *"Service Offline - This service is temporarily offline. Try again later."* | **Sí** | Temporal |
| 12 | *"Subscribers Only - This station is only available to paid last.fm subscribers"* | No | Radio, sin uso |
| 13 | *"Invalid method signature supplied"* | No | Defecto de firma o secreto incorrecto |
| 14 | *"Unauthorized Token - This token has not been authorized"* | No | Estado normal al esperar |
| 15 | *"This item is not available for streaming."* | No | **Contradice a `auth.getSession`**, §6.2 |
| 16 | *"The service is temporarily unavailable, please try again."* | **Sí** | Temporal |
| 17 | *"Login: User requires to be logged in"* | No | Sin uso previsto |
| 18 | *"Trial Expired - This user has no free radio plays left. Subscription required."* | No | Radio, sin uso |
| 19 | *"This error does not exist"* | No | Sin uso |
| 20 | *"Not Enough Content - There is not enough content to play this station"* | No | Radio, sin uso |
| 21 | *"Not Enough Members - This group does not have enough members for radio"* | No | Radio, sin uso |
| 22 | *"Not Enough Fans - This artist does not have enough fans for for radio"* | No | Radio, sin uso |
| 23 | *"Not Enough Neighbours - There are not enough neighbours for radio"* | No | Radio, sin uso |
| 24 | *"No Peak Radio - This user is not allowed to listen to radio during peak usage"* | No | Radio, sin uso |
| 25 | *"Radio Not Found - Radio station not found"* | No | Radio, sin uso |
| 26 | *"API Key Suspended - This application is not allowed to make requests to the web services"* | No | Parada de instancia |
| 27 | *"Deprecated - This type of request is no longer supported"* | No | Permanente |
| 29 | *"Rate Limit Exceded - Your IP has made too many requests in a short period, exceeding our API guidelines"* | No lo dice | Temporal por naturaleza, ver §6.3 |

### 6.2 Lo que cambia de una página a otra

Literales de [auth.getToken](https://www.last.fm/api/show/auth.getToken), [auth.getSession](https://www.last.fm/api/show/auth.getSession),
[auth.getMobileSession](https://www.last.fm/api/show/auth.getMobileSession), [track.love](https://www.last.fm/api/show/track.love),
[track.scrobble](https://www.last.fm/api/show/track.scrobble). Las páginas de método repiten una lista común y añaden
arriba sus propios códigos, de modo que **un mismo número puede aparecer dos veces en la misma página**.

| Código | `errorcodes` | Variante |
|---|---|---|
| **4** | *"Authentication Failed - …"* | `getSession`: *"Invalid authentication token supplied"* **y además** *"Authentication Failed - …"*. `getMobileSession`: *"You must use POST in order to use this method."* **y además** *"Authentication Failed - …"* |
| **6** | *"Invalid parameters - …"* | `track.love`: *"Invalid track name supplied"*. `scrobbling`: ejemplo *"Missing required parameter artist"* |
| **8** | *"… Most likely the backend service failed. Please try again."* | `getToken`: *"There was an error granting the request token. Please try again later"*. `track.love`: *"Operation Failed - Server Error. Please try again later."* Lista común: *"Operation failed - Something else went wrong"*, **sin** pedir reintento |
| **14** | *"Unauthorized Token - …"* | `getSession`: *"This token has not been authorized"* |
| **15** | *"This item is not available for streaming."* | `getSession`: *"This token has expired"* |
| **16** | *"The service is temporarily unavailable, please try again."* | Lista común: *"There was a temporary error processing your request. Please try again"* |
| **26** | *"API Key Suspended - This application is not allowed…"* | Lista común: *"Suspended API key - Access for your account has been suspended, please contact Last.fm"* |
| **29** | *"Rate Limit Exceded - …, exceeding our API guidelines"* | Lista común: *"Rate limit exceeded - Your IP has made too many requests in a short period"* |

**[INFERENCIA]** Ante una colisión, manda la página del método, porque es la específica: el 15 de `auth.getSession` es
token caducado. Y el 4 **no se puede desambiguar por el número**: sólo por `message`, que nuestro cliente descarta.

### 6.3 Reintentos: las páginas se contradicen

| Código | `errorcodes` | Páginas de método | [`/api/scrobbling`](https://www.last.fm/api/scrobbling), scrobbles |
|---|---|---|---|
| 8 | *"Please try again."* | `getToken` y `track.love`: *"Please try again later"*; lista común: sin indicación | **No:** *"All other error codes indicate the scrobble request was incorrectly formed in some way and should not be retried."* |
| 9 | *"Please re-authenticate"* | Igual | Reautenticar y reintentar |
| 11 | *"Try again later."* | Igual | **Sí** (*"try again later."*) |
| 16 | *"please try again."* | *"Please try again"* | **Sí** |
| 29 | No dice | No dice | **Por la regla general, no** |
| Now Playing | — | — | *"Now Playing requests that fail should not be retried."* |

**[INFERENCIA]** La regla de `/api/scrobbling` se escribe como *«todo lo demás es una petición mal formada»*, lo que no
encaja ni con 8 (fallo del servidor, según su propia descripción) ni con 29 (demasiadas peticiones). El literal es el que
es, y el reparto queda para decisión:

- **8 en `track.scrobble`:** el literal específico dice no reintentar; la página general dice que sí. Reintentar un scrobble
  tras un 8 **puede duplicar** si llegó a aplicarse, y la doc no aclara si se aplica. A elevar en M22.
- **29:** esperar no es «reintentar sin modificar»: la petición es correcta y el motivo es el ritmo. Ningún texto oficial
  lo indica. [TERCERO] pylast incluye 8, 11, 16 y 29 en `_RETRYABLE_STATUSES`, con un comentario *"a retry might resolve"*;
  no se vio si los reintenta de verdad.
- **Ni rastro de `Retry-After`** ni de límite numérico en estas páginas **[AUSENTE]**.

---

## 7. Comparación con lo que hay

**Leyenda:** **D** hacemos distinto de lo oficial · **S** suponíamos sin base · **F** falta · **E** documento obsoleto o erróneo.

### 7.1 `MeloraServer/src/melora/providers/lastfm_client.py`

| Línea | Tipo | Qué hay | Qué dice lo oficial | Efecto |
|---|---|---|---|---|
| `79-80` | **F** | `httpx.Client` sin cabeceras, sale el `User-Agent` por defecto de httpx **[INFERENCIA por el valor por defecto de la librería]**; el `grep` de `src` no encuentra otro sitio | *"identifiable User-Agent header on all requests"*; `lastfm.md:579` y `0012-lastfm-integration.md:93` también lo exigen. Patrón ya en `musicbrainz.py:87-90` | **Corregir antes de M22.** Más escritura, más riesgo de bloqueo |
| `51` | **D** | 4 = `TOKEN_INVALID` en todas las llamadas | Sirve en `getSession` (*"Invalid authentication token"*), pero también significa falta de permisos | §7.4, decisión |
| `51` + `link_service.py:347-350` | **D** | En `auth.getToken`, un 4 no es de instancia: `_call` lo convierte en `LastFmUnavailableError`. **No hay token que pueda ser inválido** | `getToken` sólo documenta el genérico *"Authentication Failed"*. **[INFERENCIA]** Es un problema de instancia | El admin ve «no disponible» en lugar de «error de autenticación» |
| `50-51` | **D** | 15 = token caducado | Correcto para `getSession`; `errorcodes` dice otra cosa | Correcto. Dejar la contradicción escrita en un comentario |
| `50-51` | **F** | 9 está en `TOKEN_INVALID` | Con `sk`, significa reautenticar | **Para M22:** categoría propia. Con sólo `auth.*`, no molesta |
| `181` + `link_service.py:249` | **D** | Código desconocido o no listado → `UNAVAILABLE` → pospone 60 s. Incluye **2, 3, 5, 6, 7, 27** | *"All other error codes … incorrectly formed … should not be retried."* | Una petición que nunca funcionará se repite hasta que caduca el pendiente (60 min) |
| `168-169` | **D** | HTTP distinto de 200 sin `error` → `UNAVAILABLE` → se reintenta | Ante un 400, *"retrying without modifying the request will always give the same response."* | Igual que el anterior. Menor |
| `181` | **F** | 29 es `UNAVAILABLE` a secas | `lastfm.md:571`: disyuntor global de instancia | Sin efecto real en M21; **obligatorio en M22** |
| `181` | **F** | 26 es `INSTANCE_REJECTED`, sin parada global | `lastfm.md:573` | Igual |
| `127-128` | **S** | Añade `cb` a una URL con `token`. Ninguna página documenta esa combinación | `cb` sólo en `webauth §2.1`; en escritorio **[AUSENTE]** | Inofensivo, D-290 lo asume. El ruido es de comprensión |
| `6-8`, `64` | **D** | No registra nada; el `message` se descarta | *"We recommend that your client logs all failed requests and their responses"* | **Deliberado y justificado** por seguridad. **[INFERENCIA]** Registrar `code` y `message`, nunca la petición, aclararía el 4 |
| `27-28` | **D** | `https://`, con la doc en `http://` | D-63. Sin promesa oficial salvo en móvil | Deliberado |
| `30` | **S** | `https://www.last.fm/settings/applications` | Sólo dice *"Last.fm settings screen"*; la ruta exacta no está en estas páginas | Comprobada sólo con terceros (`lastfm-link-2026-10.md:84`) |
| `139` | **D** | POST en `auth.getToken` y `auth.getSession` | Verbo **[AUSENTE]**; `/api/rest` exige POST sólo en escritura; el ejemplo de `getToken` es una URL con *query* | **[MEDIDO, D-291]** Funciona. No es garantía oficial, pero se conserva: GET llevaría los parámetros al registro |
| `139` | **S** | `data=params` codifica como formulario (espacio como `+`) | *"RFC 3986-compliant"*, *"pay attention to your url encoding"*. Sin tipo de cuerpo documentado **[AUSENTE]** | **Sin medir con espacios ni no-ASCII:** en M21 sólo viajan valores ASCII |
| `83-88` | **F** | Correcto para arrays, pero sin caso en la prueba | Regla ASCII | **Para M22:** vector con `artist[10]`, `albumArtist[0]`/`album[0]` y no-ASCII |
| `117-123` | **D** | No lee `subscriber` | `lastfm.md:332` lo guarda | Es la especificación la que sobra. Sin necesidad hoy |
| `35,40` | **D** | Tiempos 3 s por fase y 8 s en total | `lastfm.md:548` dice 10 s / 30 s | Decisión de M21, más estricta; ajustar la especificación |

**Lo que coincide con lo oficial** (dicho para no volver a revisarlo):

- Firma: `lastfm_client.py:83-88` hace orden por punto de código, concatena, añade el secreto, UTF-8 y MD5.
- `_UNSIGNED_PARAMS` (`:47`) son exactamente `format` y `callback`; `api_sig` se añade después de firmar (`:133`).
- `format=json` se añade tras firmar (`:134`).
- Error JSON `{"error": int, "message"}`: se mira el cuerpo **antes** que el HTTP (`:166-169`), como pide `/api/scrobbling`.
- `name` y `key` de `session` (`:117-118`). TTL de 60 min en `link_store.py:32`. 14 → seguir esperando (`:49`, `link_service.py:294-297`).
- 10, 13 y 26 → instancia (`:53`).

Comprobación de la expresión del token: `link_service.py:75` acepta `[A-Za-z0-9]{1,64}`, más laxa que los 32 hex oficiales,
y **correcta porque es lo prudente**: no depende de una forma no garantizada.

### 7.2 `docs/specifications/integrations/lastfm.md`

| Línea | Tipo | Qué dice | Qué es lo correcto |
|---|---|---|---|
| `20-22` | **F** | Lista de fuentes consultadas | No figuran `/api/rest`, `/api/mobileauth`, `auth.getToken` ni `auth.getMobileSession` |
| `41` | **F** | «Ordenar alfabéticamente» | Para arrays, *"according to the ASCII table"* (`track.scrobble`) |
| `41-45` | **F** | Pasos de la firma | No menciona *"Ensure your parameters are utf8 encoded"*, ni el vector oficial `ilovecher` |
| `56` y `398` | **E** | «Ninguna página oficial… menciona HTTPS» | `authspec §5`, `mobileauth` y `auth.getMobileSession` lo mencionan. Ya lo señaló `lastfm-link-2026-10.md:37`, **pero la especificación no se corrigió** |
| `64,84,95,97,103,106-108` | **E** | El callback como camino principal del flujo de escritorio | En escritorio no se redirige **[MEDIDO, D-290]**. El camino real es el «fallback» de `:114` |
| `70` | **S** | «No caduca y no se refresca» | *"infinite lifetime by default"*: **por defecto** |
| `71` | **S** | Marcado **[OFICIAL]**: «las llamadas devuelven error 9» al revocar | Inferencia razonable; **ninguna página lo une**, §4 |
| `113` | **E** | Cita *"The callback URL must be configured in your API Account"* como literal de `/api/webauth` | El extractor **no la encuentra** hoy; dice *"You will also need to set up a callback url…"*. Además, marca `cb` como [NO VERIFICADO] y ya es oficial |
| `114` | **E** | El sin-callback es un «fallback» | En nuestro flujo **es el camino normal** |
| `263` | **S** | Error 29 **por IP**: correcto, literal | La página de método lo repite. Sólo añadir que **ningún** documento oficial pide un ritmo concreto |
| `267`, `572` | **D** | Reintentar 8 con *backoff* | Contradicción oficial de §6.3: para scrobbles, *"should not be retried"* |
| `288` | **D** | 4: «revisar credenciales de instancia» | Contrario a `lastfm_client.py:51`. Ambas cosas tienen base, §7.4 |
| `284-297` | **F** | La tabla es parcial, se presenta como `/api/errorcodes` | Falta 15, con su contradicción, y los permanentes 2, 3, 5, 6, 7, 27. Las palabras de 8 y 16 sólo son las de `errorcodes` |
| `294` | **E** | «Reintentar `auth.getSession`» ante 14 | Es lo que hacemos; no aparece en la doc. Debería marcarse como **[MEDIDO]** |
| `331-332` | **E** | Se guarda `subscriber` | El cliente no lo lee |
| `375` frente a `543-545` | **E** | «1–2 req/s, 5 de pico, concurrencia ≤ 4» y «1 req/s, 5 de pico, concurrencia 2» | Contradicción interna; `MAX_CONCURRENT_LASTFM_CALLS = 4` (`link_service.py:72`) sigue la primera y el sondeo llega a ~2 llamadas/s (`m21-review-audit.md:100`) |
| `548` | **D** | Tiempos de 10 s y 30 s | El cliente usa 3 s y 8 s |
| `1.3`, l.`63-65` | **F** | Tabla de flujos | Falta el literal que **avala** usar escritorio desde móvil, y que `auth.getToken` *"Web applications do not need"* |

### 7.3 `docs/research/lastfm-link-2026-10.md`

| Línea | Tipo | Qué dice | Qué es lo correcto |
|---|---|---|---|
| `37` | **Menor** | Atribuye *"This call must be a POST made over HTTPS."* a `/api/mobileauth` y `/api/authspec §5` | La frase es de `authspec §5`; `mobileauth` usa *"has to be called via POST and HTTPS"*. Mismo fondo |
| `54` | **S** | «Desktop… [+`cb`]» como si existiera esa variante | `cb` sólo documentado en web |
| `57` | **E** | El `cb` evita registrar la URL de la instancia; IP de LAN válida | Cierto para **web**. En nuestro flujo no se usa, y el dato de multi-scrobbler es de otro flujo |
| `92` | **S** | «Mecanismo verificado: error 9» | Inferencia, §4 |

**Relacionado, fuera de los tres ficheros pedidos:** `0033-lastfm-link-architecture.md:18,22,187,193` (`cb` como parte del
híbrido, «redirige con `GET`», IP de LAN) y `m21-test-package.md:26` y `m21-lastfm-link.md:346` (la Callback URL «puede
quedar vacía», frente al *"You must also configure"* de `authspec §2.1`; que el formulario lo admita sólo tiene respaldo de
terceros, `lastfm-link-2026-10.md:45`).

### 7.4 Decisiones que hay que tomar, sin resolver aquí

1. **Error 4.** Separar por método: en `auth.getToken` es de instancia; en `auth.getSession`, token rechazado; con `sk`
   (M22), **ni** revocado seguro **ni** de instancia seguro. Registrar el `message` ayudaría a verlo.
2. **Error 8 en `track.scrobble`.** Reintentar con riesgo de duplicado, o seguir el literal de `/api/scrobbling`.
3. **`cb` en el flujo de escritorio.** Quitarlo o mantenerlo como respaldo (D-290 lo mantiene). Quitarlo elimina código
   inerte, y la decisión es del owner.

---

## 8. Lo no verificable

- **Literalidad exacta** de las citas: pasan por el extractor (§0). No hay lectura directa del HTML.
- **`/api/xml-rpc` da 404**; la página real es [`/api/xmlrpc`](https://www.last.fm/api/xmlrpc). No aporta nada: sin firma ni códigos.
- **Diagrama de flujo de `/api/scrobbling`:** es una imagen y su contenido no está en el texto. Podría matizar §6.3.
- **`/api/auth`, `/api/accounts`, `/api/account/create`:** requieren sesión, no se han abierto. El formulario de la cuenta sigue sin verse.
- **Verbo oficial** de `auth.getToken` y `auth.getSession`: POST medido, no documentado.
- **HTTPS fuera de `auth.getMobileSession`:** comprobado por uso y sin promesa escrita.
- **Qué devuelve una `sk` revocada:** ninguna página lo dice y no se ha medido.
- **Cuál de los dos 4** recibe `auth.getSession` en cada caso: sólo se distinguiría por `message`.
- **Si `cb` redirige con `token`:** D-290 no registra si iba en la URL (§3.2).
- **Tolerancia del retorno:** `/api/webauth` muestra `<callback_url>/?token=`, con barra. No se comprobó que la ruta de
  `CALLBACK_PATH` lo acepte. Sólo importaría si alguna vez se usa el flujo web.
- **Normalización Unicode, parámetros vacíos, tipo de cuerpo del POST:** la doc calla.
- **Cambios de la doc:** no hay registro de cambios, como ya se anotó el 2026-10-29.
